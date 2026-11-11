/**
 * Turning the layers of a battery model into checkboxes, one per layer.
 *
 * Every decision here rests on one fact: the layer a part belongs to is
 * decided ON THE SERVER, at upload, and travels in the file as glTF `extras`.
 * `GLTFLoader` hands those back verbatim as `object.userData`, while it
 * SANITISES the node name — the connector the CAD calls «JST XH2.54 7P»
 * arrives as `JST_XH254_7P`. So this module reads `userData.layer` and never
 * looks at a name. A viewer that matched on names would not throw and would
 * not log; it would tick a checkbox and hide nothing, and the director would
 * believe the model.
 *
 * See `Backend/core/battery_layers.py`, which writes what is read here.
 */

import type { Material, Mesh, Object3D } from 'three';

import type { CatalogLayer } from '@/api/catalog.api';

/** One checkbox: what it is called, and the objects it turns off. */
export interface LayerGroup {
    code: string;
    label: string;
    /**
     * The scene objects the switch acts on — one per mesh node of the layer.
     *
     * The object is the layer's own node, not its meshes: a CAD part exported
     * with several primitives becomes a `Group` of `Mesh`es, and hiding the
     * group is one assignment instead of three.
     */
    objects: Object3D[];
}

export interface LayerModel {
    groups: LayerGroup[];
    /** Parts governed by some checkbox — the M in «Показано N із M». */
    total: number;
    /**
     * Mesh nodes no checkbox governs.
     *
     * Zero for anything this server stamped, because since «Ж-2c» a part no
     * rule places is stamped into «Інше» rather than left out. It is counted
     * rather than assumed so that a file which somehow arrives without layers
     * is reported as incomplete instead of quietly leaving parts on screen
     * that «Сховати всі» cannot touch.
     */
    unplaced: number;
}

/** The remainder layer's code — `battery_layers.OTHER` on the server. */
export const OTHER_LAYER = 'other';

/**
 * How many CAD names the server put into «Інше» — the N of the viewer's
 * «деталей без групи» line. Read off the manifest, never off the scene: the
 * names are the CAD's, and the scene only has the sanitised ones.
 */
export function unknownPartsOf(manifest: CatalogLayer[] | null | undefined): number {
    const other = manifest?.find((layer) => layer.code === OTHER_LAYER);
    return other?.unknown_parts?.length ?? 0;
}

/**
 * Draw «Інше» in one muted material, so a part nobody named reads as «not
 * sorted yet» rather than as a real component in its CAD colours.
 *
 * Returns the materials it replaced; the caller disposes them with the scene,
 * because they are no longer reachable from it. Replaced on the meshes, never
 * on a shared material object: a material the CAD reused on a named part would
 * otherwise turn grey there too.
 */
export function paintMuted(groups: LayerGroup[], muted: Material): Material[] {
    const replaced: Material[] = [];
    for (const group of groups) {
        if (group.code !== OTHER_LAYER) continue;
        for (const object of group.objects) {
            object.traverse((child) => {
                const mesh = child as Mesh;
                if (!mesh.isMesh) return;
                const previous = mesh.material;
                if (Array.isArray(previous)) replaced.push(...previous);
                else if (previous) replaced.push(previous);
                mesh.material = muted;
            });
        }
    }
    return replaced;
}

/**
 * The nearest object at or above this one that carries a layer code.
 *
 * The walk starts at the mesh itself: a single-primitive part is loaded as a
 * `Mesh` that carries the `extras` directly, a multi-primitive part as a
 * `Group` one level up.
 */
function layerCodeOf(object: Object3D): string | null {
    const code = (object.userData as Record<string, unknown> | undefined)?.layer;
    return typeof code === 'string' && code ? code : null;
}

function carrierOf(object: Object3D): Object3D | null {
    let current: Object3D | null = object;
    while (current) {
        if (layerCodeOf(current)) return current;
        current = current.parent;
    }
    return null;
}

/**
 * Build the checkbox list for a loaded scene.
 *
 * Ordered by the manifest, which is the same list the server stored in
 * `catalog_media.layers`, so the column does not reshuffle between two models.
 * A manifest entry with nothing in the scene is dropped — an empty checkbox is
 * the lie this whole design is written to avoid — and a layer in the scene that
 * the manifest does not name is appended under its own code rather than
 * hidden, because that combination means the file and its manifest disagree
 * and somebody has to see it.
 */
export function buildLayerModel(
    root: Object3D,
    manifest: CatalogLayer[] | null | undefined,
): LayerModel {
    const byCode = new Map<string, Object3D[]>();
    const seen = new Set<Object3D>();
    let unplaced = 0;

    root.traverse((object) => {
        if (!(object as { isMesh?: boolean }).isMesh) return;
        const carrier = carrierOf(object);
        if (!carrier) {
            unplaced += 1;
            return;
        }
        if (seen.has(carrier)) return;
        seen.add(carrier);
        const code = layerCodeOf(carrier);
        if (!code) return;
        const bucket = byCode.get(code);
        if (bucket) bucket.push(carrier);
        else byCode.set(code, [carrier]);
    });

    const groups: LayerGroup[] = [];
    for (const layer of manifest ?? []) {
        const objects = byCode.get(layer.code);
        if (!objects) continue;
        groups.push({ code: layer.code, label: layer.label_uk, objects });
        byCode.delete(layer.code);
    }
    for (const [code, objects] of byCode) {
        groups.push({ code, label: code, objects });
    }

    return {
        groups,
        total: groups.reduce((sum, group) => sum + group.objects.length, 0),
        unplaced,
    };
}

/**
 * The part of `GLTFParser.associations` this module reads: which glTF node an
 * object was built from. Typed loosely on purpose — the map also holds
 * materials and textures, and only `nodes` matters here.
 */
export type NodeAssociations = ReadonlyMap<unknown, { nodes?: number | undefined }>;

/**
 * The glTF node index of a part's carrier — the `pid` the server's tree is
 * keyed by («Р-25g-b»).
 *
 * The stamp `extras.pid` wins when the file has it. A file processed before
 * the stamps existed (the plant's one waiting model, 389 parts, 30.10.2026)
 * carries only `extras.layer`, so the loader's own record of which node built
 * the object answers instead: `GLTFLoader` sets `associations.get(node).nodes`
 * to the node index for every node object, which is the carrier itself — the
 * extras land on the same object. Both give the same number on a stamped
 * file (`layerToggles.test.ts` proves it through the real loader).
 */
export function partIdOf(carrier: Object3D, associations: NodeAssociations | null): number | null {
    const stamped = (carrier.userData as Record<string, unknown> | undefined)?.pid;
    if (typeof stamped === 'number' && Number.isInteger(stamped) && stamped >= 0) return stamped;
    const node = associations?.get(carrier)?.nodes;
    return typeof node === 'number' && Number.isInteger(node) ? node : null;
}

/** One part of the scene as the tuning screen sees it: its node index and its file layer. */
export interface ScenePart {
    pid: number;
    layer: string;
    /**
     * The name on the tables the stamp wrote (`extras.name_uk`), or null in a
     * file stamped before names existed; a station's touch label then names
     * the layer alone.
     */
    name: string | null;
    object: Object3D;
}

/** The stamp's `extras.name_uk` on a part's carrier, trimmed; null when absent or empty. */
export function partNameOf(carrier: Object3D): string | null {
    const name = (carrier.userData as Record<string, unknown> | undefined)?.name_uk;
    return typeof name === 'string' && name.trim() ? name.trim() : null;
}

/**
 * Every carrier of every group, with its node index.
 *
 * A carrier the loader cannot place (no stamp, no association) is left out:
 * the server's tree has no row for it either, and a row the scene cannot
 * paint would be a switch that does nothing.
 */
export function scenePartsOf(
    groups: LayerGroup[],
    associations: NodeAssociations | null,
): ScenePart[] {
    const parts: ScenePart[] = [];
    for (const group of groups) {
        for (const object of group.objects) {
            const pid = partIdOf(object, associations);
            if (pid !== null) {
                parts.push({ pid, layer: group.code, name: partNameOf(object), object });
            }
        }
    }
    return parts.sort((a, b) => a.pid - b.pid);
}

/** How many parts are on screen, given the set of layers switched off. */
export function shownParts(groups: LayerGroup[], hidden: ReadonlySet<string>): number {
    return groups.reduce(
        (sum, group) => (hidden.has(group.code) ? sum : sum + group.objects.length),
        0,
    );
}

/**
 * Push the checkbox state onto the scene.
 *
 * Visibility lives in React and is applied here in one pass rather than being
 * read back off the objects: the scene is redrawn on demand, and a picture
 * that disagrees with its own checkboxes is the failure this replaces.
 */
export function applyVisibility(groups: LayerGroup[], hidden: ReadonlySet<string>): void {
    for (const group of groups) {
        const visible = !hidden.has(group.code);
        for (const object of group.objects) object.visible = visible;
    }
}
