import { describe, expect, it } from 'vitest';

import {
    buildPayload,
    emptyCardDraft,
    kopecksToMoney,
    moneyToKopecks,
    parseCount,
    parseWeight,
    sameBonuses,
    sameComponents,
    toBonusInputs,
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
    it('carries every column the card owns, including the nine that used to be dropped', () => {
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
        };

        expect(buildPayload(draft, 'PRO-6S3P-21700-EVE50E-01', true)).toEqual({
            name: 'PRO-6S3P-21700-EVE50E-01',
            norm: 90,
            norm_weld: 120,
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

    it('carries hryvnia to kopecks without a float in the way', () => {
        // `0.07 * 100` is 7.000000000000001 in this language, and a currency
        // that rounds on the way in is how a fortnight's total ends a kopeck
        // away from the sum of its days.
        expect(moneyToKopecks('0,07')).toBe(7);
        expect(moneyToKopecks('20,50')).toBe(2050);
        expect(moneyToKopecks('12')).toBe(1200);
        expect(moneyToKopecks('')).toBeNull();
    });

    it('shows kopecks back only when there are any', () => {
        expect(kopecksToMoney(2050)).toBe('20,50');
        expect(kopecksToMoney(1200)).toBe('12');
        expect(kopecksToMoney(7)).toBe('0,07');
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

    it('reads an empty premium as «no premium on this post»', () => {
        expect(
            toBonusInputs([
                { specialization_code: 'welder', amount: '' },
                { specialization_code: 'solderer', amount: '20,50' },
            ]),
        ).toEqual([{ specialization_code: 'solderer', bonus_kopecks: 2050 }]);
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
        expect(
            sameBonuses(
                [{ specialization_code: 'welder', bonus_kopecks: 100 }],
                [{ specialization_code: 'welder', bonus_kopecks: 200 }],
            ),
        ).toBe(false);
    });
});
