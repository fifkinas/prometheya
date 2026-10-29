import { describe, expect, it } from 'vitest';

import type { BatteryCell } from '@/api/director.api';

import { draftArticle, emptyArticleDraft, revisionOf, twoDigits } from './articleDraft';

const CELL: BatteryCell = {
    id: 1,
    code: 'EVE50E',
    manufacturer_code: 'eve',
    manufacturer: 'EVE',
    model: '50E',
    form_factor: '21700',
    chemistry: 'Li-ion',
    capacity_mah: 5000,
    nominal_voltage_mv: 3600,
    max_discharge_ma: 15000,
    datasheet_url: null,
    is_active: true,
};

/** Six series, three parallel, that cell — everything but the revision. */
const sixByThree = () => ({
    ...emptyArticleDraft(),
    series: '6',
    parallel: '3',
    cellCode: 'EVE50E',
});

/**
 * The revision box shows an offer until somebody types over it, and the article
 * is composed from whatever it shows.
 *
 * Those were two readings until 07.09.2026 and they disagreed: the field
 * displayed `nextFreeRevision` while `draftArticle` read the empty `revision`
 * string, so a director who answered all four questions saw «01» in the box, an
 * empty article under it, a blank label preview, and a «Зберегти» that would
 * have sent no name at all.
 */
describe('the revision a draft is on', () => {
    it('offers the lowest free one while the box has not been touched', () => {
        expect(revisionOf(sixByThree(), CELL, ['PRO-6S3P-21700-EVE50E-01'])).toBe(2);
    });

    it('composes the article on that offer, with nothing typed into the box', () => {
        expect(draftArticle(sixByThree(), [CELL], []).name).toBe('PRO-6S3P-21700-EVE50E-01');
    });

    it('follows S, P and the cell while they are still being answered', () => {
        // The offer is computed and never mirrored into the draft: a copy in
        // state would always be one keystroke behind what it describes.
        const draft = { ...sixByThree(), parallel: '4' };

        expect(draftArticle(draft, [CELL], ['PRO-6S3P-21700-EVE50E-01']).name).toBe(
            'PRO-6S4P-21700-EVE50E-01',
        );
    });

    it('keeps a revision the director typed on purpose, free or not', () => {
        const draft = { ...sixByThree(), revision: '1', revisionTouched: true };

        expect(revisionOf(draft, CELL, ['PRO-6S3P-21700-EVE50E-01'])).toBe(1);
    });

    it('spells nothing until a cell is chosen — the form factor comes off it', () => {
        const draft = { ...emptyArticleDraft(), series: '6', parallel: '3' };

        expect(revisionOf(draft, null, [])).toBeNull();
        expect(draftArticle(draft, [CELL], []).name).toBe('');
    });

    it('reads a typed article strictly, and drops the parts when the cell is unknown', () => {
        // What is SAVED is read by `parse`, which is the reader the server links
        // a stored name with. A card naming a cell the directory has never heard
        // of saves with five NULL parts, exactly as `_apply_article` writes it.
        const draft = {
            ...emptyArticleDraft(),
            name: 'PRO-8S4P-21700-P42A-01',
            nameTouched: true,
        };
        const built = draftArticle(draft, [CELL], []);

        expect(built.name).toBe('PRO-8S4P-21700-P42A-01');
        expect(built.parts).toBeNull();
        expect(built.cell).toBeNull();
        expect(built.byScheme).toBe(true);
    });
});

describe('an article typed beside its parts («Ж-1e»)', () => {
    it("keeps the parts of -01 under the owner's Starlink name, off the scheme", () => {
        const draft = {
            ...sixByThree(),
            name: ' PRO-6S3P-21700-EVE50E-01  (стрлк) ',
            nameTouched: true,
        };
        const built = draftArticle(draft, [CELL], []);

        expect(built.name).toBe('PRO-6S3P-21700-EVE50E-01 (стрлк)');
        expect(built.parts?.revision).toBe(1);
        expect(built.composed).toBe('PRO-6S3P-21700-EVE50E-01');
        expect(built.byScheme).toBe(false);
    });

    it('follows the parts again once the name is not touched', () => {
        const draft = { ...sixByThree(), name: 'щось інше', nameTouched: false };
        const built = draftArticle(draft, [CELL], []);

        expect(built.name).toBe('PRO-6S3P-21700-EVE50E-01');
        expect(built.byScheme).toBe(true);
    });

    it('reads the parts out of a typed article when the fields are still empty', () => {
        const draft = {
            ...emptyArticleDraft(),
            name: 'PRO-6S3P-21700-EVE50E-02',
            nameTouched: true,
        };
        const built = draftArticle(draft, [CELL], []);

        expect(built.parts).toEqual({
            cells_series: 6,
            cells_parallel: 3,
            form_factor: '21700',
            cell_code: 'EVE50E',
            revision: 2,
        });
        expect(built.byScheme).toBe(true);
    });
});

describe('the two digits a count is held as', () => {
    it('refuses a leading zero, because «PRO-06S3P-…» is not an article', () => {
        expect(twoDigits('06')).toBe('6');
    });

    it('keeps digits only, at most two of them', () => {
        expect(twoDigits('1a2b3')).toBe('12');
    });
});
