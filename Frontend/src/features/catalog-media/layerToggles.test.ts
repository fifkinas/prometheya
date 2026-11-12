import { Group, Mesh, MeshStandardMaterial, Object3D } from 'three';
import { describe, expect, it } from 'vitest';

import { shownLabels } from './stageViews';
import {
    applyVisibility,
    buildLayerModel,
    paintMuted,
    partIdOf,
    scenePartsOf,
    shownParts,
    unknownPartsOf,
} from './layerToggles';

const MANIFEST = [
    { code: 'cells', label_uk: 'Комірки 21700', node_count: 2 },
    { code: 'holder', label_uk: 'Холдер', node_count: 1 },
];

/** A part loaded as a single `Mesh`, carrying the layer code itself. */
function aPart(layer: string): Mesh {
    const mesh = new Mesh();
    mesh.userData.layer = layer;
    return mesh;
}

/**
 * A part whose CAD node has several materials.
 *
 * `GLTFLoader` loads that as a `Group` of `Mesh`es, and the extras — the layer
 * code — land on the group. This is the shape that makes the walk upward
 * necessary: read the mesh alone and exactly the multi-material parts, which
 * on this pack means the cells, come back with no layer at all.
 */
function aMultiMaterialPart(layer: string, primitives: number): Group {
    const group = new Group();
    group.userData.layer = layer;
    for (let index = 0; index < primitives; index += 1) group.add(new Mesh());
    return group;
}

function aScene(...parts: Object3D[]): Object3D {
    const root = new Object3D();
    parts.forEach((part) => root.add(part));
    return root;
}

describe('the layer switches of a model', () => {
    it('groups the parts by the code the server wrote into the file', () => {
        const model = buildLayerModel(
            aScene(aPart('cells'), aPart('cells'), aPart('holder')),
            MANIFEST,
        );

        expect(model.groups.map((group) => group.code)).toEqual(['cells', 'holder']);
        expect(model.groups[0]?.objects).toHaveLength(2);
        expect(model.total).toBe(3);
    });

    it('counts a part with several materials once, not once per material', () => {
        const model = buildLayerModel(aScene(aMultiMaterialPart('cells', 3)), MANIFEST);

        expect(model.groups[0]?.objects).toHaveLength(1);
        expect(model.unplaced).toBe(0);
    });

    it('keeps the manifest order, so the column does not reshuffle between models', () => {
        const model = buildLayerModel(aScene(aPart('holder'), aPart('cells')), MANIFEST);

        expect(model.groups.map((group) => group.label)).toEqual(['Комірки 21700', 'Холдер']);
    });

    it('drops a layer the manifest names and the file does not contain', () => {
        // A battery without a balancer is a real product. An empty checkbox
        // that hides nothing is the lie this whole design avoids.
        const model = buildLayerModel(aScene(aPart('cells')), MANIFEST);

        expect(model.groups.map((group) => group.code)).toEqual(['cells']);
    });

    it('shows a layer the manifest forgot rather than hiding it', () => {
        // File and manifest disagreeing is a fault somebody has to see, and a
        // switch under a bare code is more honest than a part nothing governs.
        const model = buildLayerModel(aScene(aPart('cells'), aPart('weld_strip')), MANIFEST);

        expect(model.groups.map((group) => group.code)).toEqual(['cells', 'weld_strip']);
        expect(model.groups[1]?.label).toBe('weld_strip');
    });

    it('counts a mesh no layer claims instead of leaving it unaccounted for', () => {
        const model = buildLayerModel(aScene(aPart('cells'), new Mesh()), MANIFEST);

        expect(model.unplaced).toBe(1);
        expect(model.total).toBe(1);
    });

    it('turns a whole group off in one go', () => {
        const model = buildLayerModel(aScene(aMultiMaterialPart('cells', 3), aPart('holder')), [
            ...MANIFEST,
        ]);

        applyVisibility(model.groups, new Set(['cells']));

        expect(model.groups[0]?.objects[0]?.visible).toBe(false);
        expect(model.groups[1]?.objects[0]?.visible).toBe(true);
    });

    it('reports how many parts are on screen', () => {
        const model = buildLayerModel(
            aScene(aPart('cells'), aPart('cells'), aPart('holder')),
            MANIFEST,
        );

        expect(shownParts(model.groups, new Set())).toBe(3);
        expect(shownParts(model.groups, new Set(['cells']))).toBe(1);
        expect(shownParts(model.groups, new Set(['cells', 'holder']))).toBe(0);
    });

    it('produces no switches at all for a model that has no layers', () => {
        // A connector or a reel of wire is one object; the server classifies
        // neither, and a viewer showing one checkbox called «all of it» would
        // be furniture.
        const model = buildLayerModel(aScene(new Mesh()), null);

        expect(model.groups).toEqual([]);
        expect(model.unplaced).toBe(1);
    });
});

describe('«Інше», the layer for parts no rule named («Ж-2c»)', () => {
    const WITH_OTHER = [
        ...MANIFEST,
        {
            code: 'other',
            label_uk: 'Інше',
            node_count: 2,
            unknown_parts: ['Bracket 7', 'Spacer M3'],
        },
    ];

    it('is a switch like any other, last, by the manifest', () => {
        const model = buildLayerModel(
            aScene(aPart('other'), aPart('cells'), aPart('other')),
            WITH_OTHER,
        );

        expect(model.groups.map((group) => group.label)).toEqual(['Комірки 21700', 'Інше']);
        expect(model.unplaced).toBe(0);
    });

    it('counts the unknown names off the manifest, not off the scene', () => {
        expect(unknownPartsOf(WITH_OTHER)).toBe(2);
        expect(unknownPartsOf(MANIFEST)).toBe(0);
        expect(unknownPartsOf(null)).toBe(0);
    });

    it('paints only the «Інше» meshes muted and hands back what it replaced', () => {
        const shared = new MeshStandardMaterial();
        const named = aPart('cells');
        const unnamed = aPart('other');
        named.material = shared;
        unnamed.material = shared;
        const model = buildLayerModel(aScene(named, unnamed), WITH_OTHER);
        const muted = new MeshStandardMaterial();

        const replaced = paintMuted(model.groups, muted);

        expect(unnamed.material).toBe(muted);
        expect(named.material).toBe(shared);
        expect(replaced).toEqual([shared]);
    });
});

/**
 * A binary glTF of four nodes, built here because the repo carries no model
 * fixture: an unnamed root, a one-primitive part and a two-primitive part
 * that carry the server's stamp `extras.pid`, and a part with only
 * `extras.layer` — the shape of the plant's model processed before the stamps
 * existed (30.10.2026). One triangle serves every primitive, and the first
 * mesh is shared by two nodes, as the CAD's instances are.
 */
function aGlb(rootExtras?: Record<string, unknown>): ArrayBuffer {
    const positions = new Float32Array([0, 0, 0, 1, 0, 0, 0, 1, 0]);
    const json = {
        asset: { version: '2.0' },
        scene: 0,
        scenes: [{ nodes: [0] }],
        nodes: [
            { children: [1, 2, 3] },
            { mesh: 0, extras: { layer: 'cells', pid: 1 } },
            { mesh: 1, extras: { layer: 'holder', pid: 2 } },
            { mesh: 0, extras: { layer: 'other' } },
        ],
        meshes: [
            { primitives: [{ attributes: { POSITION: 0 } }] },
            { primitives: [{ attributes: { POSITION: 0 } }, { attributes: { POSITION: 0 } }] },
        ],
        accessors: [
            {
                bufferView: 0,
                componentType: 5126,
                count: 3,
                type: 'VEC3',
                min: [0, 0, 0],
                max: [1, 1, 0],
            },
        ],
        bufferViews: [{ buffer: 0, byteOffset: 0, byteLength: positions.byteLength }],
        buffers: [{ byteLength: positions.byteLength }],
        ...(rootExtras ? { extras: rootExtras } : {}),
    };
    let text = JSON.stringify(json);
    while (text.length % 4 !== 0) text += ' ';
    const jsonBytes = new TextEncoder().encode(text);
    const binBytes = new Uint8Array(positions.buffer);
    const total = 12 + 8 + jsonBytes.length + 8 + binBytes.length;
    const out = new ArrayBuffer(total);
    const view = new DataView(out);
    view.setUint32(0, 0x46546c67, true);
    view.setUint32(4, 2, true);
    view.setUint32(8, total, true);
    view.setUint32(12, jsonBytes.length, true);
    view.setUint32(16, 0x4e4f534a, true);
    new Uint8Array(out, 20, jsonBytes.length).set(jsonBytes);
    const binAt = 20 + jsonBytes.length;
    view.setUint32(binAt, binBytes.length, true);
    view.setUint32(binAt + 4, 0x004e4942, true);
    new Uint8Array(out, binAt + 8, binBytes.length).set(binBytes);
    return out;
}

describe('the node index of a part («Р-25g-b»)', () => {
    it('is one number from the stamp and from the loader, and the loader answers for an unstamped part', async () => {
        const { GLTFLoader } = await import('three/examples/jsm/loaders/GLTFLoader.js');
        const gltf = await new GLTFLoader().parseAsync(aGlb(), '');
        const model = buildLayerModel(gltf.scene, null);
        const carriers = model.groups.flatMap((group) => group.objects);
        expect(carriers).toHaveLength(3);

        const associations = gltf.parser.associations;
        let compared = 0;
        for (const carrier of carriers) {
            const stamped = (carrier.userData as { pid?: number }).pid;
            if (stamped === undefined) continue;
            expect(associations.get(carrier)?.nodes).toBe(stamped);
            compared += 1;
        }
        expect(compared).toBe(2);

        const parts = scenePartsOf(model.groups, associations);
        expect(parts.map((part) => [part.pid, part.layer])).toEqual([
            [1, 'cells'],
            [2, 'holder'],
            [3, 'other'],
        ]);
    });

    it('prefers the stamp, falls back to the association, and gives up without either', () => {
        const stamped = new Mesh();
        stamped.userData.pid = 7;
        const plain = new Mesh();
        const lost = new Mesh();
        const associations = new Map<unknown, { nodes?: number }>([
            [stamped, { nodes: 99 }],
            [plain, { nodes: 4 }],
        ]);

        expect(partIdOf(stamped, associations)).toBe(7);
        expect(partIdOf(plain, associations)).toBe(4);
        expect(partIdOf(lost, associations)).toBeNull();
        expect(partIdOf(plain, null)).toBeNull();
    });
});

describe('a layer renamed for the plant reaches the viewer («Р-25g-d»)', () => {
    it('is the switch on the card and the word in the station legend after the refresh', async () => {
        // What the refresh writes into the file's root extras after «Холдер»
        // was renamed «Рамка» on «Система»: the manifest with the new label and
        // the stage views. The viewer reads both off the file; there is no
        // second source of labels.
        const { GLTFLoader } = await import('three/examples/jsm/loaders/GLTFLoader.js');
        const gltf = await new GLTFLoader().parseAsync(
            aGlb({
                layers: [
                    { code: 'cells', label_uk: 'Комірки 21700', node_count: 1 },
                    { code: 'holder', label_uk: 'Рамка', node_count: 1 },
                    { code: 'other', label_uk: 'Інше', node_count: 1 },
                ],
                stage_views: { assembly: { cells: 'shown', holder: 'shown', other: 'ghost' } },
            }),
            '',
        );
        const root = gltf.userData as {
            layers: { code: string; label_uk: string; node_count: number }[];
            stage_views: { assembly: Record<string, 'shown' | 'ghost' | 'hidden'> };
        };
        const model = buildLayerModel(gltf.scene, root.layers);
        expect(model.groups.map((group) => group.label)).toEqual([
            'Комірки 21700',
            'Рамка',
            'Інше',
        ]);

        // The station's legend is built from the same groups (ModelViewer's `labelOf`).
        const labelOf = new Map(model.groups.map((group) => [group.code, group.label]));
        expect(shownLabels(root.stage_views.assembly, labelOf)).toEqual(['Комірки 21700', 'Рамка']);
    });
});
