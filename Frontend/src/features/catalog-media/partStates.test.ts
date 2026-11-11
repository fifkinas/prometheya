import { describe, expect, it } from 'vitest';

import { resolvePartStates, shownCount, type PartState } from './partStates';

const PARTS = [
    { pid: 1, layer: 'cells' },
    { pid: 2, layer: 'cells' },
    { pid: 3, layer: 'holder' },
    { pid: 4, layer: 'other' },
];

function states(
    over: Partial<{
        hiddenLayers: Set<string>;
        own: Map<number, PartState>;
        selection: Set<number> | null;
    }> = {},
) {
    return resolvePartStates({
        parts: PARTS,
        hiddenLayers: over.hiddenLayers ?? new Set(),
        own: over.own ?? new Map(),
        selection: over.selection ?? null,
    });
}

describe('the state of each part («Р-25g-b»)', () => {
    it('shows everything when nothing is switched off or selected', () => {
        expect([...states().values()]).toEqual(['shown', 'shown', 'shown', 'shown']);
    });

    it('hides a whole layer by its eye', () => {
        const result = states({ hiddenLayers: new Set(['cells']) });
        expect(result.get(1)).toBe('hidden');
        expect(result.get(2)).toBe('hidden');
        expect(result.get(3)).toBe('shown');
    });

    it('hides one part by its own eye, and pales one by its own state', () => {
        const result = states({
            own: new Map<number, PartState>([
                [3, 'hidden'],
                [4, 'ghost'],
            ]),
        });
        expect(result.get(3)).toBe('hidden');
        expect(result.get(4)).toBe('ghost');
        expect(result.get(1)).toBe('shown');
    });

    it('pales everything outside the selection and keeps the selection shown', () => {
        const result = states({ selection: new Set([1, 2]) });
        expect(result.get(1)).toBe('shown');
        expect(result.get(2)).toBe('shown');
        expect(result.get(3)).toBe('ghost');
        expect(result.get(4)).toBe('ghost');
    });

    it('never brings a hidden part back pale because something else was selected', () => {
        const result = states({ hiddenLayers: new Set(['holder']), selection: new Set([1]) });
        expect(result.get(3)).toBe('hidden');
    });

    it('keeps a selected part hidden when its layer is off', () => {
        const result = states({ hiddenLayers: new Set(['cells']), selection: new Set([1]) });
        expect(result.get(1)).toBe('hidden');
    });

    it('counts pale parts as on screen and hidden ones as not', () => {
        const result = states({ hiddenLayers: new Set(['holder']), selection: new Set([1]) });
        expect(shownCount(result)).toBe(3);
    });
});
