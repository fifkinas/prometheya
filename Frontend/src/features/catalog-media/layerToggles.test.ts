import { Group, Mesh, MeshStandardMaterial, Object3D } from 'three';
import { describe, expect, it } from 'vitest';

import {
    applyVisibility,
    buildLayerModel,
    paintMuted,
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
