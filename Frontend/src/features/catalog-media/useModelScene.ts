/**
 * The three.js side of the catalogue viewer: one scene, built and torn down
 * by one effect.
 *
 * Everything imperative lives in here so that `ModelViewer` stays a component
 * that renders a box and a list of switches. Three rules shape it, and each
 * one is a measurement rather than a preference:
 *
 * 1. **Nothing is drawn unless something changed.** There is no animation
 *    loop. A card open on a wall tablet beside the line must not hold a core
 *    to spin a battery nobody is looking at, so a frame is scheduled by the
 *    controls, by a resize, or by a checkbox — and by nothing else.
 * 2. **Textures are decoded from the bytes, never through a `blob:` URL.**
 *    See `decodeTexturesFromBytes` below; this is the difference between a
 *    model and a white silhouette on svarog.net.ua.
 * 3. **The lighting constants are the ones the owner signed off on
 *    07.09.2026**, and they were arrived at by measuring renders rather than
 *    by looking. The numbers and the windows they have to land in are in
 *    `docs/3d-models.md`; changing one here without re-measuring there
 *    silently undoes that work.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import {
    Box3,
    Color,
    DirectionalLight,
    MathUtils,
    MeshStandardMaterial,
    NeutralToneMapping,
    PerspectiveCamera,
    PMREMGenerator,
    Scene,
    Sphere,
    Texture,
    Vector3,
    WebGLRenderer,
    type Material,
    type Mesh,
    type Object3D,
} from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import type { GLTF, GLTFParser } from 'three/examples/jsm/loaders/GLTFLoader.js';

import { z } from 'zod';

import { CatalogLayerSchema } from '@/api/catalog.api';

import {
    applyVisibility,
    buildLayerModel,
    OTHER_LAYER,
    paintMuted,
    shownParts,
    unknownPartsOf,
    type LayerGroup,
} from './layerToggles';

/** What the owner signed off on, on his own screen, on 07.09.2026. */
const LIGHT = {
    /** Above the texture's own luminance on purpose — a monitor is not a bench. */
    exposure: 1.2,
    /** The room environment at full strength; the metals have nothing else to reflect. */
    environment: 1.0,
    /** One directional light, no hemisphere fill: it puts a direction on the cylinders. */
    key: 0.5,
} as const;

/** Where the key light hangs, and the direction the camera returns to. */
const KEY_POSITION = new Vector3(3, 5, 4);
const HOME_DIRECTION = new Vector3(1, 0.6, 1).normalize();

/** The card picture is square whatever shape the panel is. */
const SNAPSHOT_SIDE = 512;

const LOAD_FAILED =
    'Модель не відкрилася. Перевірте зв’язок і відкрийте картку ще раз; якщо не допомогло — завантажте файл наново.';

const TEXTURES_FAILED =
    'Текстури не завантажилися — колір деталей несправжній. Оновіть сторінку; якщо колір не повернувся, покажіть цю картку програмісту.';

/** The part of a glTF image definition this module reads. */
interface GltfImage {
    bufferView?: number;
    mimeType?: string;
    extras?: Record<string, unknown>;
}

/**
 * The camera box the upload step wrote into the file's root extras.
 *
 * Parsed rather than trusted: it arrives as `userData`, which three.js types
 * as `any`, and a malformed box would put the camera at NaN and show a blank
 * canvas with nothing in the console.
 */
const FrameBoxSchema = z.object({ min: z.array(z.number()), max: z.array(z.number()) });

export type ModelStatus = 'loading' | 'ready' | 'failed' | 'lost';

export interface ModelSceneOptions {
    /**
     * The box the canvas is put into.
     *
     * Owned by the component rather than handed back by this hook: a ref that
     * travels out through a returned object is a ref read during render at
     * every call site, which the React Compiler refuses — rightly, since it
     * cannot see that this one is only ever dereferenced inside an effect.
     */
    containerRef: React.RefObject<HTMLDivElement | null>;
    /** The relative URL of the stored model, or undefined while the row loads. */
    url: string | undefined;
    /**
     * Called once with a square WebP of the home view, and only when the card
     * has no picture of its model yet. What happens to it is the caller's
     * business: a viewer that failed to send a thumbnail must still show the
     * model.
     */
    onSnapshot?: ((snapshot: File) => void) | undefined;
    /**
     * Turn the model slowly for its first `AUTO_ROTATE_MS`, then stop («У-4»).
     *
     * For the station's cards, where nobody is holding a mouse: the pack is
     * seen from every side before anybody touches it. It stops by itself so a
     * tablet does not render sixty frames a second for a whole shift, and it
     * never starts when the person asked the system for less motion.
     */
    autoRotate?: boolean | undefined;
}

/** How long a station card turns its model before it settles. */
export const AUTO_ROTATE_MS = 12_000;

export interface ModelScene {
    status: ModelStatus;
    /** The Ukrainian sentence to show instead of the model, when there is one. */
    error: string | null;
    /**
     * The Ukrainian sentence to show BESIDE a model that loaded badly.
     *
     * Separate from `error` because the model is on screen and usable: it is
     * the colours that cannot be believed, and hiding a pack somebody can
     * still count the cells of would be the worse answer.
     */
    warning: string | null;
    groups: LayerGroup[];
    hidden: ReadonlySet<string>;
    shown: number;
    total: number;
    unplaced: number;
    /** CAD names the server put into «Інше» («Ж-2c»); 0 when every part has a group. */
    unknownParts: number;
    setLayerHidden: (code: string, hidden: boolean) => void;
    showAll: () => void;
    hideAll: () => void;
    goHome: () => void;
}

/** Everything the effect owns, in one object so the cleanup can reach all of it. */
interface Stage {
    renderer: WebGLRenderer;
    scene: Scene;
    camera: PerspectiveCamera;
    controls: OrbitControls;
    model: Object3D | null;
    frameBox: { min: number[]; max: number[] } | null;
    home: { position: Vector3; target: Vector3 } | null;
    touched: boolean;
    pending: number;
    disposed: boolean;
    /**
     * Materials taken off «Інше»'s meshes by `paintMuted`, plus the muted one.
     * No longer reachable from the scene, so `disposeTree` cannot find them.
     */
    retired: Material[];
}

/**
 * Decode packed textures straight from the bytes, with no URL in between.
 *
 * `GLTFLoader` wraps each image's bufferView in a `Blob`, calls
 * `URL.createObjectURL`, and hands that to `ImageBitmapLoader` — which
 * FETCHES it. A fetch of a `blob:` URL is governed by `connect-src`, and the
 * production policy in `Frontend/nginx-ssl.conf` is `connect-src 'self' wss:
 * https://*.sentry.io`, with no `blob:` in it. Measured 07.09.2026 in a
 * sandbox carrying the same policy: every texture request refused, and the
 * pack rendered as a white silhouette with nothing on screen to say why.
 *
 * Widening the CSP is the wrong trade for a picture on a card, so the URL is
 * removed instead — `createImageBitmap` on the `Blob` itself never asks a
 * policy anything. `docs/3d-models.md` («When the model renders white») has
 * the measurement.
 *
 * Hooked on through `GLTFLoader.register`, whose callback is handed the parser
 * for exactly this kind of thing. It replaces one method on one instance; the
 * loader class is untouched, so a three.js upgrade cannot silently keep a
 * patched copy alive.
 */
function decodeTexturesFromBytes(parser: GLTFParser): void {
    const cache = new Map<number, Promise<Texture>>();
    const original = parser.loadImageSource.bind(parser);
    // `parser.json` is typed `any` by the addon's definitions. Narrowed once,
    // here, to the two fields this function reads — so that a change in the
    // file's shape is a type error rather than an undefined at run time.
    const json = parser.json as { images?: GltfImage[] };

    parser.loadImageSource = (sourceIndex, loader) => {
        const sourceDef = json.images?.[sourceIndex];
        // An image living in a separate file is refused at upload, so this is
        // unreachable for anything this server stored. It defers to the loader
        // rather than throwing: a viewer is not the place to discover a rule
        // the validator already enforces.
        if (sourceDef?.bufferView === undefined) return original(sourceIndex, loader);

        const cached = cache.get(sourceIndex);
        // Cloned, exactly as the original does: two textures may share one
        // image and each needs its own wrap and filter settings. The clone
        // shares the decoded bitmap, so it costs nothing on the GPU.
        if (cached) return cached.then((texture) => texture.clone());

        const decoded = parser
            .getDependency('bufferView', sourceDef.bufferView)
            .then((bufferView: ArrayBuffer) =>
                // glTF requires `mimeType` on an image stored in a bufferView,
                // so the fallback is unreachable; the decoder sniffs the bytes
                // in any case and an empty type is what «I did not say» means.
                createImageBitmap(new Blob([bufferView], { type: sourceDef.mimeType ?? '' }), {
                    // glTF's colour pipeline expects straight alpha; letting
                    // the browser premultiply darkens every cut edge of the
                    // masked textures the strip and the wrap are drawn with.
                    premultiplyAlpha: 'none',
                }),
            )
            .then((bitmap: ImageBitmap) => {
                const texture = new Texture(bitmap);
                texture.needsUpdate = true;
                if (sourceDef.extras && typeof sourceDef.extras === 'object') {
                    texture.userData = { ...sourceDef.extras };
                }
                texture.userData.mimeType = sourceDef.mimeType ?? '';
                return texture;
            });

        cache.set(sourceIndex, decoded);
        return decoded;
    };
}

/**
 * True when the file carries pictures and not one of them arrived.
 *
 * `GLTFLoader` answers a refused image with a material that has no `map`, and
 * `loadTextureImage` swallows the reason with a `.catch`, so a pack whose
 * textures were all refused draws in its bare base colours and nothing on
 * screen says a word. That is the white-silhouette fault of `docs/3d-models.md`,
 * and the decoder above is what prevents it — but a fault this quiet is worth
 * a second, independent check that costs one walk of the tree.
 *
 * The count of declared textures is what keeps it honest: a connector exported
 * with plain colours has no pictures to lose, and warning about one would be
 * an alarm on a correct file.
 */
function texturesAreMissing(gltf: GLTF): boolean {
    const json = gltf.parser.json as { textures?: unknown[] };
    if (!json.textures?.length) return false;

    let mapped = false;
    gltf.scene.traverse((object) => {
        const mesh = object as Mesh;
        if (mapped || !mesh.isMesh) return;
        const materials = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
        mapped = materials.some((material) => (material as { map?: unknown }).map != null);
    });
    return !mapped;
}

/** Free the GPU memory of everything under an object, once. */
function disposeTree(root: Object3D): void {
    const materials = new Set<Material>();
    root.traverse((object) => {
        const mesh = object as Mesh;
        if (!mesh.isMesh) return;
        mesh.geometry?.dispose();
        const material = mesh.material;
        if (Array.isArray(material)) material.forEach((entry) => materials.add(entry));
        else if (material) materials.add(material);
    });
    disposeMaterials(materials);
}

/** Free each material and every texture it holds. Twice is harmless in three.js. */
function disposeMaterials(materials: ReadonlySet<Material>): void {
    for (const material of materials) {
        // Every map a standard material can carry, found by type rather than
        // by name: the list of slots grows with three.js, and a missed one is
        // a texture left on the GPU that nothing will ever free.
        for (const value of Object.values(material as unknown as Record<string, unknown>)) {
            if (value instanceof Texture) value.dispose();
        }
        material.dispose();
    }
}

/**
 * The colour «Інше» is drawn in: the page's own muted ink token, so it follows
 * the palette in `index.css` and is never a hex of its own. A plain grey when
 * the token cannot be read (a test, a stylesheet not yet applied).
 */
function mutedColour(element: Element): Color {
    const token = getComputedStyle(element).getPropertyValue('--color-ink-muted').trim();
    const colour = new Color('grey');
    if (token) colour.setStyle(token);
    return colour;
}

export function useModelScene({
    containerRef,
    url,
    onSnapshot,
    autoRotate,
}: ModelSceneOptions): ModelScene {
    const stageRef = useRef<Stage | null>(null);
    const snapshotRef = useRef(onSnapshot);
    // Read once when the scene is built, like the snapshot callback: the
    // effect below rebuilds on the URL and nothing else.
    const autoRotateRef = useRef(autoRotate);
    // Held in a ref so that a card refetching its row does not tear the scene
    // down and rebuild it: the effect below depends on the URL and nothing
    // else, and this is what lets the callback change underneath it.
    useEffect(() => {
        snapshotRef.current = onSnapshot;
    }, [onSnapshot]);

    const [status, setStatus] = useState<ModelStatus>('loading');
    const [error, setError] = useState<string | null>(null);
    const [warning, setWarning] = useState<string | null>(null);
    const [groups, setGroups] = useState<LayerGroup[]>([]);
    const [unplaced, setUnplaced] = useState(0);
    const [unknownParts, setUnknownParts] = useState(0);
    const [hidden, setHidden] = useState<ReadonlySet<string>>(() => new Set());

    useEffect(() => {
        const container = containerRef.current;
        if (!container || !url) return;

        setStatus('loading');
        setError(null);
        setWarning(null);
        setGroups([]);
        setUnplaced(0);
        setUnknownParts(0);
        setHidden(new Set());

        const renderer = new WebGLRenderer({
            antialias: true,
            // Transparent, so the box takes the page's own surface colour in
            // both themes. A colour read out of CSS into the scene would have
            // to be re-read on every theme change; this cannot go stale.
            alpha: true,
            powerPreference: 'high-performance',
            // Off: the snapshot is taken by calling render() and toBlob() in
            // the same task, so nothing has to survive between frames.
            preserveDrawingBuffer: false,
        });
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
        // Khronos PBR Neutral: hue-preserving, with its shoulder starting at
        // 0.76, which is what lets the exposure sit above the albedo without
        // blowing out the metals. ACES was here before and turned the green
        // wrap (texture mean 81, 188, 75) olive.
        renderer.toneMapping = NeutralToneMapping;
        renderer.toneMappingExposure = LIGHT.exposure;
        container.appendChild(renderer.domElement);

        const scene = new Scene();
        // Stated rather than left to the default, because it is a measured
        // value: the first attempt at an over-exposed pack cut this to 0.5 and
        // produced the under-exposure that came back as the next complaint.
        scene.environmentIntensity = LIGHT.environment;

        const camera = new PerspectiveCamera(40, 1, 0.01, 100);
        const controls = new OrbitControls(camera, renderer.domElement);
        controls.enableDamping = true;
        controls.dampingFactor = 0.08;
        const lessMotion =
            typeof window.matchMedia === 'function' &&
            window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        controls.autoRotate = Boolean(autoRotateRef.current) && !lessMotion;
        controls.autoRotateSpeed = 1.5;
        const settle = controls.autoRotate
            ? window.setTimeout(() => {
                  controls.autoRotate = false;
              }, AUTO_ROTATE_MS)
            : 0;

        const stage: Stage = {
            renderer,
            scene,
            camera,
            controls,
            model: null,
            frameBox: null,
            home: null,
            touched: false,
            pending: 0,
            disposed: false,
            retired: [],
        };
        stageRef.current = stage;

        /**
         * Draw once, and let damping ask for the next frame if it moved.
         *
         * `controls.update()` dispatches «change» only when the camera
         * actually moved, so the chain stops by itself once the glide settles
         * and the tablet goes back to zero frames a second.
         */
        const draw = () => {
            stage.pending = 0;
            if (stage.disposed) return;
            controls.update();
            renderer.render(scene, camera);
        };
        const requestRender = () => {
            if (stage.pending || stage.disposed) return;
            stage.pending = requestAnimationFrame(draw);
        };
        controls.addEventListener('change', requestRender);

        // Metal with nothing to reflect renders black in three.js. The room is
        // generated here rather than fetched: an HDR file would need a CSP
        // token and a round trip, for a picture on a card.
        const pmrem = new PMREMGenerator(renderer);
        scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
        pmrem.dispose();

        const key = new DirectionalLight(0xffffff, LIGHT.key);
        key.position.copy(KEY_POSITION);
        scene.add(key);

        /**
         * Fit the pack's bounding SPHERE into the tighter field of view.
         *
         * The box comes from the file — `extras.frame_box`, the world box of
         * the cells layer written at upload — so the camera frames the pack
         * and not the leads hanging off it. Fitting the BOX is what a first
         * attempt reaches for, and it clips the moment the long side turns
         * towards the camera; the sphere holds at every angle. A portrait
         * phone fits it to the width, a monitor to the height.
         */
        const frame = () => {
            if (!stage.model) return;
            const centre = new Vector3();
            let radius: number;
            if (stage.frameBox) {
                const sphere = new Box3(
                    new Vector3().fromArray(stage.frameBox.min),
                    new Vector3().fromArray(stage.frameBox.max),
                ).getBoundingSphere(new Sphere());
                centre.copy(sphere.center);
                radius = sphere.radius;
            } else {
                const sphere = new Box3()
                    .setFromObject(stage.model)
                    .getBoundingSphere(new Sphere());
                centre.copy(sphere.center);
                radius = sphere.radius;
            }
            if (!(radius > 0)) radius = 1;

            const fovV = MathUtils.degToRad(camera.fov);
            const fovH = 2 * Math.atan(Math.tan(fovV / 2) * camera.aspect);
            const distance = (radius / Math.sin(Math.min(fovV, fovH) / 2)) * 1.02;
            camera.near = distance / 100;
            camera.far = distance * 100;
            camera.updateProjectionMatrix();
            camera.position.copy(centre).addScaledVector(HOME_DIRECTION, distance);
            controls.target.copy(centre);
            controls.minDistance = distance * 0.2;
            controls.maxDistance = distance * 4;
            controls.update();
            stage.home = { position: camera.position.clone(), target: centre.clone() };
            requestRender();
        };

        const resize = () => {
            const width = container.clientWidth;
            const height = container.clientHeight;
            if (!width || !height) return;
            // The style is updated too, which is what keeps the canvas inside
            // its box: with the buffer sized and the element left alone, the
            // canvas lays out at its own pixel width — several times the box —
            // and the model sits outside the visible corner of it.
            renderer.setSize(width, height);
            camera.aspect = width / height;
            camera.updateProjectionMatrix();
            // A phone turned sideways changes the fit. Refit only while the
            // person has not taken the camera themselves — moving somebody's
            // view because a keyboard opened is worse than a loose framing.
            if (stage.model && !stage.touched) frame();
            requestRender();
        };
        const observer = new ResizeObserver(resize);
        observer.observe(container);

        const markTouched = () => {
            stage.touched = true;
        };
        renderer.domElement.addEventListener('pointerdown', markTouched, { once: true });

        const onContextLost = (event: Event) => {
            // Prevented so the browser is free to restore the context later;
            // meanwhile the person is told what happened instead of being left
            // looking at a grey square.
            event.preventDefault();
            setStatus('lost');
        };
        renderer.domElement.addEventListener('webglcontextlost', onContextLost);

        /**
         * The card picture: the home view, square, whatever shape the panel is.
         *
         * Taken in this task, immediately after a render, because the drawing
         * buffer is not preserved between frames. `toBlob` copies the bitmap
         * when it is called and encodes afterwards, so restoring the size on
         * the next line is safe.
         */
        const takeSnapshot = () => {
            const send = snapshotRef.current;
            if (!send || !stage.model) return;
            const ratio = renderer.getPixelRatio();
            const position = camera.position.clone();
            const target = controls.target.clone();

            // Ratio 1 as well as a square buffer, so the picture is 512x512
            // exactly. At the device ratio of a phone it would be 1536 across,
            // which the server would only shrink again.
            renderer.setPixelRatio(1);
            // `false`: the buffer changes shape, the canvas on screen must not
            // — the person is looking at it while this happens.
            renderer.setSize(SNAPSHOT_SIDE, SNAPSHOT_SIDE, false);
            camera.aspect = 1;
            frame();
            renderer.render(scene, camera);
            renderer.domElement.toBlob((blob) => {
                if (!blob || stage.disposed) return;
                send(new File([blob], 'model.webp', { type: 'image/webp' }));
            }, 'image/webp');

            renderer.setPixelRatio(ratio);
            camera.position.copy(position);
            controls.target.copy(target);
            // Puts the buffer, the aspect and the framing back in one call,
            // rather than restoring four numbers by hand and getting the
            // pixel-ratio multiplication wrong in one of them.
            resize();
        };

        const loader = new GLTFLoader();
        loader.register((parser) => {
            decodeTexturesFromBytes(parser);
            return { name: 'PROMETHEYA_textures_without_a_blob_url' };
        });

        loader.load(
            url,
            (gltf: GLTF) => {
                if (stage.disposed) return;
                stage.model = gltf.scene;
                // `GLTFLoader` copies the glTF's root extras into
                // `gltf.userData`, which is why the upload step writes the
                // manifest and the camera box there: the viewer has both the
                // moment parsing ends and never makes a second request.
                const root = gltf.userData as { layers?: unknown; frame_box?: unknown };
                const box = FrameBoxSchema.safeParse(root.frame_box);
                stage.frameBox = box.success ? box.data : null;
                scene.add(gltf.scene);

                const manifest = CatalogLayerSchema.array().safeParse(root.layers);
                const layers = buildLayerModel(gltf.scene, manifest.data);
                if (layers.groups.some((group) => group.code === OTHER_LAYER)) {
                    // Matte and in the page's muted ink, read once here: the
                    // parts are «not sorted yet», not a component to admire.
                    const muted = new MeshStandardMaterial({
                        color: mutedColour(container),
                        metalness: 0,
                        roughness: 0.9,
                    });
                    stage.retired.push(muted, ...paintMuted(layers.groups, muted));
                }
                setGroups(layers.groups);
                setUnplaced(layers.unplaced);
                setUnknownParts(unknownPartsOf(manifest.data));

                if (texturesAreMissing(gltf)) setWarning(TEXTURES_FAILED);

                resize();
                frame();
                draw();
                setStatus('ready');
                takeSnapshot();
            },
            undefined,
            () => {
                if (stage.disposed) return;
                setStatus('failed');
                setError(LOAD_FAILED);
            },
        );

        return () => {
            stage.disposed = true;
            if (stage.pending) cancelAnimationFrame(stage.pending);
            if (settle) window.clearTimeout(settle);
            observer.disconnect();
            controls.removeEventListener('change', requestRender);
            renderer.domElement.removeEventListener('pointerdown', markTouched);
            renderer.domElement.removeEventListener('webglcontextlost', onContextLost);
            controls.dispose();
            if (stage.model) disposeTree(stage.model);
            disposeMaterials(new Set(stage.retired));
            scene.environment?.dispose();
            renderer.dispose();
            // Without this the context lingers until the collector runs, and a
            // browser gives a tab about sixteen of them: open seventeen cards
            // in an afternoon and the seventeenth is a grey box.
            renderer.forceContextLoss();
            renderer.domElement.remove();
            stageRef.current = null;
        };
    }, [containerRef, url]);

    // Visibility is React's, and the scene is told about it — never the other
    // way round. A picture that disagrees with its own checkboxes is the
    // failure this whole layer exists to prevent.
    useEffect(() => {
        const stage = stageRef.current;
        if (!stage || !groups.length) return;
        applyVisibility(groups, hidden);
        stage.renderer.render(stage.scene, stage.camera);
    }, [groups, hidden]);

    const setLayerHidden = useCallback((code: string, isHidden: boolean) => {
        setHidden((previous) => {
            const next = new Set(previous);
            if (isHidden) next.add(code);
            else next.delete(code);
            return next;
        });
    }, []);

    const showAll = useCallback(() => setHidden(new Set()), []);
    const hideAll = useCallback(
        () => setHidden(new Set(groups.map((group) => group.code))),
        [groups],
    );

    const goHome = useCallback(() => {
        const stage = stageRef.current;
        if (!stage?.home) return;
        stage.camera.position.copy(stage.home.position);
        stage.controls.target.copy(stage.home.target);
        stage.controls.update();
        stage.renderer.render(stage.scene, stage.camera);
    }, []);

    return {
        status,
        error,
        warning,
        groups,
        hidden,
        shown: shownParts(groups, hidden),
        total: groups.reduce((sum, group) => sum + group.objects.length, 0),
        unplaced,
        unknownParts,
        setLayerHidden,
        showAll,
        hideAll,
        goHome,
    };
}
