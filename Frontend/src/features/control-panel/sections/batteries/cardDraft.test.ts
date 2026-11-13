import { describe, expect, it } from 'vitest';

import { BatteryConfigSchema, BatteryNormsSchema, type BatteryConfig } from '@/api/director.api';
import {
    buildPayload,
    draftChanged,
    draftFromCard,
    emptyCardDraft,
    cmToMm,
    mmToCm,
    parseCount,
    parseLengthCm,
    parseWeight,
    sameComponents,
    toComponentInputs,
} from './cardDraft';

/**
 * The card PUT writes the payload as it stands — an omitted key lands as NULL —
 * so what this builder leaves out is what the save erases.
 *
 * That is not hypothetical. Between backend push 1 and 07.09.2026 the payload
 * type carried the five fields the form of 20.08.2026 had, and saving any card
 * wrote NULL over the welding norm, both extra weights and all six description
 * columns. Nothing on screen said so and nothing refused: the director pressed
 * «Зберегти» on a card he had just filled in and the fields came back empty.
 */
describe('the payload a card is saved as', () => {
    it('carries every column the card owns, including the twelve that used to be dropped', () => {
        const draft = {
            ...emptyCardDraft(),
            norm: '90',
            norm_weld: '120',
            weight: '1,95',
            weight_gross: '2,10',
            weight_box: '12,4',
            weight_unit: 'кг',
            units_per_box: '6',
            display_name: 'Акумулятор 6S3P',
            modification: 'STR',
            options: 'з балансиром',
            geometry: 'прямокутна',
            cell_layout: '3 ряди по 6',
            video_url: 'https://example.org/test',
            wire_length_cm: '15',
            balancer_length_cm: '7,5',
            weld_strip: 'Никелированная, 0.20x10 2 слоя',
            preferred_label_kind: 'battery_small' as const,
            // «Ж-1f»: the article breaks after its first word on every sticker.
            label_title_break: 1,
            label_title_font: null,
        };

        expect(buildPayload(draft, 'PRO-6S3P-21700-EVE50E-01', true)).toEqual({
            name: 'PRO-6S3P-21700-EVE50E-01',
            norm: 90,
            norm_weld: 120,
            // «КЯ-18»: no date typed is today, sent as null. «У-5b»: no assembly
            // or testing norm, and no date of one, is sent at all.
            norm_valid_from: null,
            norm_weld_valid_from: null,
            weight: '1,95',
            weight_gross: '2,10',
            weight_box: '12,4',
            weight_unit: 'кг',
            is_active: true,
            units_per_box: 6,
            display_name: 'Акумулятор 6S3P',
            modification: 'STR',
            options: 'з балансиром',
            geometry: 'прямокутна',
            cell_layout: '3 ряди по 6',
            video_url: 'https://example.org/test',
            wire_length_mm: 150,
            balancer_length_mm: 75,
            weld_strip: 'Никелированная, 0.20x10 2 слоя',
            preferred_label_kind: 'battery_small',
            label_title_break: 1,
            label_title_font: null,
            label_lines: [],
        });
    });

    it('says the welding norm is unset rather than one, when nobody has timed it', () => {
        // NULL is not zero and not one: `norm` reads 1 on every live card
        // because that is what the form shipped with, and the journal line
        // prints «норма зварювання не задана» instead of a number nobody stands
        // behind.
        const payload = buildPayload(emptyCardDraft(), 'PRO-1S1P-21700-EVE50E-01', true);

        expect(payload.norm_weld).toBeNull();
        expect(payload.units_per_box).toBeNull();
        expect(payload.display_name).toBeNull();
    });

    it('drops the unit once there is no weight left for it to measure', () => {
        // A unit standing alone is a leftover the next person to fill a weight
        // in would inherit silently — and a wrong unit on a sticker is the
        // month of «кг кг» again.
        const draft = { ...emptyCardDraft(), weight_unit: 'кг' };

        expect(buildPayload(draft, 'PRO-1S1P-21700-EVE50E-01', true).weight_unit).toBeNull();
    });

    it('keeps the unit while any one of the three weights is filled in', () => {
        const draft = { ...emptyCardDraft(), weight_unit: 'кг', weight_box: '12,4' };

        expect(buildPayload(draft, 'PRO-1S1P-21700-EVE50E-01', true).weight_unit).toBe('кг');
    });

    it('is one builder for «Зберегти» and «В архів», differing by the boolean', () => {
        // Two builders is how the archive shortcut came to write one field one
        // way and the save button another.
        const draft = { ...emptyCardDraft(), norm: '90', modification: 'STR' };
        const saved = buildPayload(draft, 'PRO-6S3P-21700-EVE50E-01', true);
        const archived = buildPayload(draft, 'PRO-6S3P-21700-EVE50E-01', false);

        expect(archived).toEqual({ ...saved, is_active: false });
    });

    it('leaves out a label line nobody gave a caption to', () => {
        // It would print as «: значення». An empty VALUE is a different thing —
        // that is how a line is switched off without deleting it.
        const draft = {
            ...emptyCardDraft(),
            label_lines: [
                { label: 'Ємність', value: '5000 мАг' },
                { label: '  ', value: 'нічия' },
                { label: 'Напруга', value: '' },
            ],
        };

        expect(buildPayload(draft, 'PRO-1S1P-21700-EVE50E-01', true).label_lines).toEqual([
            { label: 'Ємність', value: '5000 мАг' },
            { label: 'Напруга', value: '' },
        ]);
    });
});

describe('what a person types into a number', () => {
    it('refuses the unit the sticker appends itself', () => {
        // The defect of 04.09.2026: the unit was typed into the weight field
        // and the renderer added its own. There is nowhere for it to land now.
        expect(parseWeight('1,95 кг')).toBe('1,95');
    });

    it('writes a dot as the comma the sticker prints', () => {
        expect(parseWeight('1.95')).toBe('1,95');
    });

    it('reads an emptied field as «не вказано» and never as zero', () => {
        expect(parseCount('')).toBeNull();
        expect(parseCount('0')).toBeNull();
        expect(parseCount('90')).toBe(90);
    });
});

describe('the rows a full-replacement list sends', () => {
    it('holds back a half-typed line rather than refusing the whole card', () => {
        expect(
            toComponentInputs([
                { material_id: 0, quantity: '2' },
                { material_id: 4, quantity: '' },
                { material_id: 5, quantity: '0' },
                { material_id: 6, quantity: '0,5' },
            ]),
        ).toEqual([{ material_id: 6, quantity_per_unit: 0.5 }]);
    });

    it('does not call a reordered list a change', () => {
        // The order of a replacement list carries no meaning to the server, and
        // a write nobody asked for is a journal line nobody can explain.
        expect(
            sameComponents(
                [
                    { material_id: 4, quantity_per_unit: 2 },
                    { material_id: 1, quantity_per_unit: 8 },
                ],
                [
                    { material_id: 1, quantity_per_unit: 8 },
                    { material_id: 4, quantity_per_unit: 2 },
                ],
            ),
        ).toBe(true);
    });
});

/**
 * The card asks for centimetres and the column stores millimetres («Ж-3»).
 *
 * The catalogue this came from spells one column three ways — «15 см», «7,5 см»
 * and «10см» — and the whole reason the schema holds millimetres is that the
 * disagreement stops here instead of travelling to every reader downstream.
 * These two functions are the only place the two units meet, on this side.
 */
describe('a lead length between the bench and the column', () => {
    it('turns the centimetres a person types into whole millimetres', () => {
        expect(cmToMm('15')).toBe(150);
        expect(cmToMm('7,5')).toBe(75);
        expect(cmToMm('0,5')).toBe(5);
    });

    it('reads an empty field as «not measured» rather than as zero', () => {
        // Zero centimetres of lead is not a battery anybody ships, and
        // `ck_battery_configs_wire_length` refuses it — so a cleared field has
        // to travel as null, not as a 0 the server would throw out.
        expect(cmToMm('')).toBeNull();
        expect(cmToMm('0')).toBeNull();
        expect(cmToMm('0,0')).toBeNull();
    });

    it('shows the stored millimetres back as centimetres, tenths only when there are any', () => {
        expect(mmToCm(150)).toBe('15');
        expect(mmToCm(75)).toBe('7,5');
        expect(mmToCm(5)).toBe('0,5');
        expect(mmToCm(null)).toBe('');
    });

    it('survives the round trip both ways', () => {
        for (const millimetres of [5, 75, 100, 150, 1200]) {
            expect(cmToMm(mmToCm(millimetres))).toBe(millimetres);
        }
    });

    it('keeps one decimal place and no more', () => {
        // A tenth of a centimetre IS one millimetre. Accepting «7,55» would be
        // a field taking a number the card then rounded, and a measurement that
        // changes between typing it and reading it back is worse than one the
        // field refused.
        expect(parseLengthCm('7,55')).toBe('7,5');
        expect(parseLengthCm('7.5')).toBe('7,5');
        expect(parseLengthCm('15 см')).toBe('15');
        expect(parseLengthCm('07')).toBe('7');
    });

    it('carries the three bench facts into the payload', () => {
        const payload = buildPayload(
            {
                ...emptyCardDraft(),
                wire_length_cm: '15',
                balancer_length_cm: '7,5',
                weld_strip: 'Никелированная, 0.20x10 2 слоя',
            },
            'PRO-6S3P-21700-EVE50E-01',
            true,
        );
        expect(payload.wire_length_mm).toBe(150);
        expect(payload.balancer_length_mm).toBe(75);
        expect(payload.weld_strip).toBe('Никелированная, 0.20x10 2 слоя');
    });
});

describe('the dated norms («КЯ-18»)', () => {
    it('sends the date a changed norm runs from, and null for today', () => {
        const draft = { ...emptyCardDraft(), norm: '24', norm_valid_from: '2026-10-15' };
        const payload = buildPayload(draft, 'PRO-1S1P-21700-EVE50E-01', true);
        expect(payload.norm).toBe(24);
        expect(payload.norm_valid_from).toBe('2026-10-15');
        expect(payload.norm_weld_valid_from).toBeNull();
        expect(payload).not.toHaveProperty('norm_assemble_valid_from');
        expect(payload).not.toHaveProperty('norm_test_valid_from');
    });
});

describe('BatteryNormsSchema', () => {
    it("accepts the route's shape, a cleared norm included", () => {
        const parsed = BatteryNormsSchema.parse({
            in_force: [{ task: 'welding', norm: null, valid_from: '2026-10-31' }],
            history: [
                {
                    id: 3,
                    task: 'welding',
                    norm: null,
                    valid_from: '2026-10-31',
                    set_at: '2026-10-31T12:00:00+02:00',
                    set_by_name: 'Директор',
                    note: null,
                },
            ],
        });
        expect(parsed.in_force[0]?.norm).toBeNull();
        // «КЯ-18b»: a row at the floor of the record comes without a date.
        const seed = BatteryNormsSchema.parse({
            in_force: [{ task: 'soldering', norm: 8, valid_from: null }],
            history: [
                {
                    id: 1,
                    task: 'soldering',
                    norm: 8,
                    valid_from: null,
                    set_at: '2026-10-31T12:00:00+02:00',
                    set_by_name: 'картка батареї',
                    note: 'перенесено з картки',
                },
            ],
        });
        expect(seed.in_force[0]?.valid_from).toBeNull();
        expect(seed.history[0]?.valid_from).toBeNull();
        // «КЯ-18c»: a shadowed correction rides on the task, null when there is none.
        const shadowed = BatteryNormsSchema.parse({
            in_force: [
                {
                    task: 'welding',
                    norm: 40,
                    valid_from: '2026-11-01',
                    correction: { norm: 20, from: '2026-10-29', to: '2026-10-31' },
                },
                {
                    task: 'soldering',
                    norm: 8,
                    valid_from: null,
                    correction: { norm: null, from: null, to: '2026-10-31' },
                },
                { task: 'welding', norm: 5, valid_from: null, correction: null },
            ],
            history: [],
        });
        expect(shadowed.in_force[0]?.correction).toEqual({
            norm: 20,
            from: '2026-10-29',
            to: '2026-10-31',
        });
        expect(shadowed.in_force[1]?.correction?.from).toBeNull();
        expect(shadowed.in_force[2]?.correction).toBeNull();
        expect(() =>
            BatteryNormsSchema.parse({
                in_force: [
                    {
                        task: 'welding',
                        norm: 40,
                        valid_from: null,
                        correction: { norm: 20, from: null },
                    },
                ],
                history: [],
            }),
        ).toThrow();
        expect(() =>
            BatteryNormsSchema.parse({
                in_force: [{ task: 'packing', norm: 1, valid_from: '2026-10-31' }],
                history: [],
            }),
        ).toThrow();
    });
});

// «b2-fix-1»: «Налаштування моделі» replaces the battery card, so it stays shut
// while the form holds an unsaved field.
const CARD = {
    id: 7,
    name: 'PRO-6S3P',
    norm: 10,
    norm_weld: null,
    weight: '1,32',
    weight_gross: null,
    weight_box: null,
    weight_unit: 'кг',
    is_active: true,
    units_per_box: 9,
    cells_series: null,
    cells_parallel: null,
    form_factor: null,
    cell_code: null,
    revision: null,
    display_name: null,
    modification: null,
    options: null,
    geometry: null,
    cell_layout: null,
    video_url: null,
    wire_length_mm: null,
    balancer_length_mm: null,
    weld_strip: null,
    preferred_label_kind: 'battery_spec',
    label_lines: [{ label: 'Ємність', value: '15 Ah' }],
} as BatteryConfig;

describe('draftChanged', () => {
    it('reads a card just opened as unchanged', () => {
        expect(draftChanged(draftFromCard(CARD), CARD)).toBe(false);
    });

    it('reads a typed field as changed', () => {
        expect(draftChanged({ ...draftFromCard(CARD), weight: '1,4' }, CARD)).toBe(true);
    });

    it('reads a sticker line edited as changed', () => {
        const draft = draftFromCard(CARD);
        draft.label_lines = [{ label: 'Ємність', value: '16 Ah' }];
        expect(draftChanged(draft, CARD)).toBe(true);
    });

    it('reads a value typed and typed back as unchanged', () => {
        const draft = { ...draftFromCard(CARD), norm: '12' };
        expect(draftChanged({ ...draft, norm: '10' }, CARD)).toBe(false);
    });
});

// «У-5b» (13.11.2026): only welding and soldering keep a norm.
describe('the two norms («У-5b»)', () => {
    it('a stored card round-trips through the draft with no assembly or testing norm', () => {
        const draft = draftFromCard({ ...CARD, norm: 24, norm_weld: 40 });
        expect(draft).not.toHaveProperty('norm_assemble');
        expect(draft).not.toHaveProperty('norm_test');
        const payload = buildPayload(draft, CARD.name, true);
        expect([payload.norm, payload.norm_weld]).toEqual([24, 40]);
        expect(payload).not.toHaveProperty('norm_assemble');
        expect(payload).not.toHaveProperty('norm_test');
        expect(draftChanged(draft, { ...CARD, norm: 24, norm_weld: 40 })).toBe(false);
    });

    it('an older reply that still carries the two norms parses, and drops them', () => {
        const parsed = BatteryConfigSchema.parse({ ...CARD, norm_assemble: 200, norm_test: 50 });
        expect(parsed.norm).toBe(CARD.norm);
        expect(parsed).not.toHaveProperty('norm_assemble');
        expect(parsed).not.toHaveProperty('norm_test');
    });

    it('a dated row names only welding or soldering', () => {
        expect(() =>
            BatteryNormsSchema.parse({
                in_force: [{ task: 'assembly', norm: 5, valid_from: null }],
                history: [],
            }),
        ).toThrow();
    });
});
