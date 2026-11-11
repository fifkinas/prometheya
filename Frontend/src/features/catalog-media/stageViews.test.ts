import { describe, expect, it } from 'vitest';

import type { StageViewsBlock } from '@/api/catalog.api';

import { resolvePartStates } from './partStates';
import {
    countsLine,
    hasSavedDifferences,
    isEditableStage,
    ownFromView,
    shownLabels,
    solderOnlyView,
    stateCounts,
    viewsDiffer,
    waitingStages,
    waitingWords,
} from './stageViews';

const PARTS = [
    { pid: 1, layer: 'cells' },
    { pid: 2, layer: 'cells' },
    { pid: 3, layer: 'holder' },
    { pid: 4, layer: 'solder' },
    { pid: 5, layer: 'insulation' },
];

const SOLDERING = {
    solder: 'shown',
    cells: 'ghost',
    holder: 'ghost',
    insulation: 'hidden',
} as const;

describe('a view applied to the parts («Р-25g-c»)', () => {
    it('gives each part its layer state, and its own eye still hides it', () => {
        const own = ownFromView(PARTS, SOLDERING, new Map([[4, 'hidden']]));
        expect(Object.fromEntries(own)).toEqual({
            1: 'ghost',
            2: 'ghost',
            3: 'ghost',
            4: 'hidden',
            5: 'hidden',
        });
    });

    it('shows a layer the view does not name', () => {
        expect(ownFromView([{ pid: 9, layer: 'glue' }], SOLDERING).get(9)).toBe('shown');
    });

    it('goes through the part-state function unchanged, a selection still paling the rest', () => {
        const own = ownFromView(PARTS, SOLDERING);
        const states = resolvePartStates({
            parts: PARTS,
            hiddenLayers: new Set(),
            own,
            selection: new Set([4]),
        });
        expect(states.get(4)).toBe('shown');
        expect(states.get(1)).toBe('ghost');
        expect(states.get(5)).toBe('hidden');
    });

    it('counts parts in each state, never layers', () => {
        const counts = stateCounts(ownFromView(PARTS, SOLDERING));
        expect(counts).toEqual({ shown: 1, ghost: 3, hidden: 1 });
        expect(countsLine(counts)).toBe('Показано 1 · фоном 3 · сховано 1');
    });

    it('keeps only the solder for «Показати лише точки пайки»', () => {
        expect(solderOnlyView(['cells', 'solder', 'shell'])).toEqual({
            cells: 'ghost',
            solder: 'shown',
            shell: 'ghost',
        });
    });

    it('offers no view for the testing stage', () => {
        expect(isEditableStage('welding')).toBe(true);
        expect(isEditableStage('testing')).toBe(false);
        expect(isEditableStage('packing')).toBe(false);
    });
});

describe('comparing views', () => {
    it('differs when one layer changed, a missing layer counting as shown', () => {
        expect(viewsDiffer(SOLDERING, { ...SOLDERING })).toBe(false);
        expect(viewsDiffer(SOLDERING, { ...SOLDERING, cells: 'shown' })).toBe(true);
        expect(viewsDiffer({ cells: 'shown' }, {})).toBe(false);
        expect(viewsDiffer({ cells: 'ghost' }, {})).toBe(true);
    });

    const block = (over: Partial<StageViewsBlock> = {}): StageViewsBlock => ({
        stages: [
            { code: 'assembly', label_uk: 'Збірка' },
            { code: 'welding', label_uk: 'Зварювання' },
            { code: 'soldering', label_uk: 'Паяння' },
            { code: 'testing', label_uk: 'ВТК' },
        ],
        states: ['shown', 'ghost', 'hidden'],
        defaults: { soldering: SOLDERING },
        saved: { assembly: {}, welding: {}, soldering: {}, testing: {} },
        effective: { soldering: SOLDERING },
        on_file: { soldering: SOLDERING },
        ...over,
    });

    it('knows when the card has saved differences', () => {
        expect(hasSavedDifferences(block(), 'soldering')).toBe(false);
        expect(
            hasSavedDifferences(block({ saved: { soldering: { cells: 'shown' } } }), 'soldering'),
        ).toBe(true);
    });

    it('names the views the file on the tables does not carry yet', () => {
        expect(waitingStages(block())).toEqual([]);
        const moved = block({ effective: { soldering: { ...SOLDERING, cells: 'shown' } } });
        expect(waitingStages(moved)).toEqual([{ code: 'soldering', label: 'Паяння' }]);
        // A file without views shows the whole product: a non-default view waits.
        expect(waitingStages(block({ on_file: null })).map((stage) => stage.code)).toEqual([
            'soldering',
        ]);
    });

    it('words one waiting view and several', () => {
        expect(waitingWords([])).toBeNull();
        expect(waitingWords(['Паяння'])).toBe('вигляд «Паяння» ще не на столах');
        expect(waitingWords(['Збірка', 'Паяння'])).toBe(
            'вигляди «Збірка», «Паяння» ще не на столах',
        );
    });

    it('lists the shown layers in the view order, only those the model has', () => {
        const labels = new Map([
            ['solder', 'Точки пайки'],
            ['cells', 'Комірки 21700'],
        ]);
        expect(shownLabels({ balancer: 'shown', solder: 'shown', cells: 'ghost' }, labels)).toEqual(
            ['Точки пайки'],
        );
    });
});
