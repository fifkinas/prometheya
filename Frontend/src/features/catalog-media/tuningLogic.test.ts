import { describe, expect, it } from 'vitest';

import type { PendingJob, PendingState, TuningGroup } from '@/api/catalog.api';

import {
    buildTree,
    groupOfPid,
    layerByPid,
    partRows,
    publishButton,
    reasonWords,
    ruleFor,
    screenStateOf,
} from './tuningLogic';

const LAYERS = [
    { code: 'cells', label_uk: 'Комірки 21700' },
    { code: 'holder', label_uk: 'Холдер' },
    { code: 'other', label_uk: 'Інше' },
];

function aGroup(overrides: Partial<TuningGroup>): TuningGroup {
    return {
        part: 'p',
        cad_name: 'Part',
        count: 1,
        pids: [1],
        layer: 'cells',
        layer_label: 'Комірки 21700',
        name_uk: 'Комірка',
        mark: null,
        guessed_word: null,
        match_kind: 'name',
        match_key: 'Part',
        draft: false,
        was: null,
        members: [],
        reasons: [],
        ...overrides,
    };
}

const CELLS = aGroup({
    part: 'cell',
    cad_name: 'CELL_21700',
    count: 6,
    pids: [1, 2, 3, 4, 5, 6],
    name_uk: 'Комірка 21700',
});
const HOLDER = aGroup({
    part: 'holder',
    cad_name: 'Holder_top',
    count: 2,
    pids: [7, 8],
    layer: 'holder',
    layer_label: 'Холдер',
    name_uk: 'Холдер верхній',
    mark: 'guessed',
    guessed_word: 'holder',
});
const NAMELESS = aGroup({
    part: 'look:I05',
    cad_name: '',
    count: 8,
    pids: [9, 10, 11, 12, 13, 14, 15, 16],
    layer: 'other',
    layer_label: 'Інше',
    name_uk: 'без назви ([Color I05])',
    mark: 'unnamed',
    match_kind: 'appearance',
    match_key: '[Color I05]',
});
const GROUPS = [CELLS, HOLDER, NAMELESS];

describe('buildTree', () => {
    it('arranges groups under their layers in display order, counting parts', () => {
        const tree = buildTree(GROUPS, LAYERS, '', 'all');

        expect(tree.layers.map((layer) => [layer.code, layer.label, layer.parts])).toEqual([
            ['cells', 'Комірки 21700', 6],
            ['holder', 'Холдер', 2],
            ['other', 'Інше', 8],
        ]);
        expect(tree.totalParts).toBe(16);
        expect(tree.layerCount).toBe(3);
        // Counts are in parts, never in groups: 2 guessed + 8 nameless.
        expect(tree.markedParts).toBe(10);
        expect(tree.unnamedParts).toBe(8);
        expect(tree.unnamedGroups).toBe(1);
        expect(tree.layers.find((layer) => layer.code === 'other')?.danger).toBe(true);
        expect(tree.layers.find((layer) => layer.code === 'holder')?.danger).toBe(false);
    });

    it('searches the name on the tables and the CAD name, a member’s own name included', () => {
        expect(buildTree(GROUPS, LAYERS, 'холдер', 'all').layers.map((l) => l.code)).toEqual([
            'holder',
        ]);
        expect(buildTree(GROUPS, LAYERS, 'cell_217', 'all').layers.map((l) => l.code)).toEqual([
            'cells',
        ]);
        const withMember = [
            aGroup({
                ...CELLS,
                members: [
                    {
                        pid: 3,
                        layer: 'cells',
                        layer_label: 'Комірки 21700',
                        name_uk: 'Комірка з датчиком',
                        draft: true,
                    },
                ],
            }),
        ];
        expect(buildTree(withMember, LAYERS, 'датчик', 'all').layers).toHaveLength(1);
        expect(buildTree(GROUPS, LAYERS, 'нічого такого', 'all').layers).toHaveLength(0);
    });

    it('keeps only marked groups under «Лише з позначками», the totals untouched', () => {
        const tree = buildTree(GROUPS, LAYERS, '', 'marked');

        expect(tree.layers.map((layer) => [layer.code, layer.parts])).toEqual([
            ['holder', 2],
            ['other', 8],
        ]);
        expect(tree.totalParts).toBe(16);
    });
});

describe('partRows and the pid lookups', () => {
    const drafted = aGroup({
        ...CELLS,
        members: [
            {
                pid: 4,
                layer: 'other',
                layer_label: 'Інше',
                name_uk: 'Комірка запасна',
                draft: true,
            },
        ],
    });

    it('opens ×N into one row per pid, a member with its own values', () => {
        const rows = partRows(drafted);

        expect(rows).toHaveLength(6);
        expect(rows[3]).toEqual({
            pid: 4,
            name_uk: 'Комірка запасна',
            layer: 'other',
            layer_label: 'Інше',
            draft: true,
            own: true,
        });
        expect(rows[0]).toMatchObject({ pid: 1, name_uk: 'Комірка 21700', own: false });
    });

    it('puts a member in its own layer and finds the group of any pid', () => {
        const layers = layerByPid([drafted, HOLDER]);

        expect(layers.get(1)).toBe('cells');
        expect(layers.get(4)).toBe('other');
        expect(layers.get(8)).toBe('holder');
        expect(groupOfPid(GROUPS, 12)?.part).toBe('look:I05');
        expect(groupOfPid(GROUPS, 99)).toBeNull();
    });
});

describe('reasonWords («Р-25h»)', () => {
    const GROUP = aGroup({
        pids: [1, 2, 3, 4, 5, 6],
        reasons: [
            { pid: 1, kind: 'name', name: null },
            { pid: 2, kind: 'ancestor', name: 'XT90H-F with cover' },
            { pid: 3, kind: 'material', name: 'solder' },
            { pid: 4, kind: 'rule', name: null },
            { pid: 5, kind: 'other', name: null },
        ],
    });

    it('says each kind in the words the editor prints', () => {
        expect(reasonWords(GROUP, 1)).toBe('за назвою');
        expect(reasonWords(GROUP, 2)).toBe('за деталлю вище: XT90H-F with cover');
        expect(reasonWords(GROUP, 3)).toBe('за матеріалом: solder');
        expect(reasonWords(GROUP, 4)).toBe('ваше правило');
    });

    it('says nothing for «Інше» or a part the server gave no reason for', () => {
        expect(reasonWords(GROUP, 5)).toBeNull();
        expect(reasonWords(GROUP, 6)).toBeNull();
        expect(reasonWords(aGroup({}), 1)).toBeNull();
    });
});

describe('ruleFor', () => {
    const base = { subject: 'live' as const, geometrySha: 'g'.repeat(64), cardOnly: false };

    it('sends nothing when nothing was changed', () => {
        expect(
            ruleFor({ ...base, group: CELLS, pid: null, name: 'Комірка 21700 ', layer: 'cells' }),
        ).toBeNull();
    });

    it('names a CAD-name group by its name, for the whole plant unless ticked', () => {
        expect(
            ruleFor({ ...base, group: CELLS, pid: null, name: 'Елемент', layer: 'cells' }),
        ).toEqual({
            subject: 'live',
            match_kind: 'name',
            match_key: 'Part',
            name_uk: 'Елемент',
            card_only: false,
        });
        expect(
            ruleFor({
                ...base,
                group: CELLS,
                pid: null,
                name: 'Елемент',
                layer: 'cells',
                cardOnly: true,
            })?.card_only,
        ).toBe(true);
    });

    it('names a nameless group by its look, never with card_only', () => {
        expect(
            ruleFor({
                ...base,
                subject: 'pending',
                group: NAMELESS,
                pid: null,
                name: 'Термопрокладка',
                layer: 'other',
            }),
        ).toEqual({
            subject: 'pending',
            match_kind: 'appearance',
            match_key: '[Color I05]',
            name_uk: 'Термопрокладка',
        });
    });

    it('names one opened part by its node index, valid for this geometry only', () => {
        expect(
            ruleFor({
                ...base,
                group: NAMELESS,
                pid: 11,
                name: 'без назви ([Color I05])',
                layer: 'holder',
            }),
        ).toEqual({
            subject: 'live',
            match_kind: 'node',
            match_key: '11',
            media_sha: 'g'.repeat(64),
            layer_code: 'holder',
        });
    });

    it('carries a name a draft already gave when only the layer changes', () => {
        const renamed = aGroup({
            ...CELLS,
            name_uk: 'Елемент',
            draft: true,
            was: { layer: 'cells', layer_label: 'Комірки 21700', name_uk: 'Комірка 21700' },
        });

        expect(
            ruleFor({ ...base, group: renamed, pid: null, name: 'Елемент', layer: 'holder' }),
        ).toMatchObject({ name_uk: 'Елемент', layer_code: 'holder' });
    });
});

describe('publishButton', () => {
    it('names the drafts, offers a rewrite for a stale file, and is off with neither', () => {
        expect(publishButton(3, false)).toEqual({
            label: 'Показувати на столах: 3 зміни',
            enabled: true,
        });
        expect(publishButton(1, true).label).toBe('Показувати на столах: 1 зміна');
        expect(publishButton(0, true)).toEqual({
            label: 'Оновити модель на столах',
            enabled: true,
        });
        expect(publishButton(0, false).enabled).toBe(false);
    });

    it('is enabled for a saved stage view that waits, and drafts still win the label', () => {
        expect(publishButton(0, true, 1)).toEqual({
            label: 'Показувати на столах',
            enabled: true,
        });
        expect(publishButton(0, false, 2).enabled).toBe(true);
        expect(publishButton(2, true, 1).label).toBe('Показувати на столах: 2 зміни');
    });
});

describe('screenStateOf', () => {
    const LIVE = {
        sha256: 'a'.repeat(64),
        byte_size: 1,
        uploaded_by_name: 'Програміст Д.',
        updated_at: '2026-11-08T09:00:00Z',
        confirmed_at: '2026-11-08T09:00:00Z',
        confirmed_by_name: 'Гончар С.',
    };
    const job = (status: PendingJob['status']): PendingJob => ({
        id: 1,
        status,
        original_name: 'pack.glb',
        size_in: 1,
        created_at: null,
        started_at: null,
        finished_at: null,
        attempts: 0,
        report: null,
        uploaded_by_name: 'Програміст Д.',
        size_out: null,
        sha256: null,
        v: null,
        layers: null,
    });
    const state = (j: PendingJob | null, live: boolean): PendingState => ({
        job: j,
        worker_alive: true,
        live: live ? LIVE : null,
    });

    it('waits on a job in the queue or being compressed', () => {
        expect(screenStateOf(state(job('queued'), false), false)).toEqual({
            kind: 'processing',
            hasLive: false,
        });
        expect(screenStateOf(state(job('processing'), true), false)).toEqual({
            kind: 'processing',
            hasLive: true,
        });
    });

    it('tunes the processed model even with a confirmed one on the tables', () => {
        expect(screenStateOf(state(job('ready'), true), false)).toEqual({
            kind: 'tune',
            subject: 'pending',
            hasLive: true,
        });
    });

    it('says a failure first, then tunes the live model when asked', () => {
        expect(screenStateOf(state(job('failed'), true), false).kind).toBe('failed');
        expect(screenStateOf(state(job('failed'), true), true)).toEqual({
            kind: 'tune',
            subject: 'live',
            hasLive: true,
        });
        expect(screenStateOf(state(job('failed'), false), true).kind).toBe('failed');
    });

    it('tunes the live model with no job, and has nothing to open with neither', () => {
        expect(screenStateOf(state(null, true), false)).toEqual({
            kind: 'tune',
            subject: 'live',
            hasLive: true,
        });
        expect(screenStateOf(state(null, false), false)).toEqual({ kind: 'none' });
    });
});
