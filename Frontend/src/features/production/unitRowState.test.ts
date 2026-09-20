import { describe, expect, it } from 'vitest';

import type { UnitState } from '@/api/production.api';

import { unitRow, UNIT_ROW_TONE } from './unitRowState';

const state = (over: Partial<UnitState> = {}): UnitState => ({
    serial: '0000000017',
    current_stage: 'printed',
    assembled_at: null,
    ...over,
});

describe('while the answer is still on its way', () => {
    it('says nothing rather than calling a scanned pack unscanned', () => {
        expect(unitRow('0000000017', undefined)).toEqual({
            text: null,
            reprintable: true,
            tone: 'idle',
        });
    });
});

describe('what became of one serial', () => {
    it('a number off the roll that nobody put on a holder', () => {
        expect(unitRow('0000000017', [state()])).toEqual({
            text: 'Не відскановано',
            reprintable: true,
            tone: 'idle',
        });
    });

    it('a pack, with the hour the bench scanned it', () => {
        expect(
            unitRow('0000000017', [
                state({ current_stage: 'assembled', assembled_at: '2026-09-20T09:12:00+00:00' }),
            ]),
        ).toEqual({ text: 'Зібрано о 12:12', reprintable: true, tone: 'done' });
    });

    it('the hour is Kyiv’s, not the browser’s', () => {
        const winter = unitRow('0000000017', [
            state({ current_stage: 'assembled', assembled_at: '2026-01-20T09:05:00+00:00' }),
        ]);
        expect(winter.text).toBe('Зібрано о 11:05');
    });

    it('a stamp the server sends in a shape no clock reads still says the pack is built', () => {
        expect(
            unitRow('0000000017', [
                state({ current_stage: 'assembled', assembled_at: 'позавчора' }),
            ]),
        ).toEqual({ text: 'Зібрано', reprintable: true, tone: 'done' });
    });

    it('a label in the bin', () => {
        expect(unitRow('0000000017', [state({ current_stage: 'discarded' })])).toEqual({
            text: 'Викинуто',
            reprintable: false,
            tone: 'gone',
        });
    });

    it('a label the database no longer holds is absent from the answer, not blank on the row', () => {
        expect(unitRow('0000000017', [state({ serial: '0000000018' })])).toEqual({
            text: 'Стерто назавжди',
            reprintable: false,
            tone: 'gone',
        });
    });
});

describe('a pack whose assembly scan is not the current pass’s', () => {
    // Two shapes reach here: a pack minted before «П-1», when the mint itself
    // stood for assembly and no scan was written; and a pack the foreman sent
    // back for rework, which is welded again on pass 2 without passing the
    // assembly bench. Both name where the pack stands instead of calling it
    // unscanned, and both keep the button — a scuffed sticker needs its
    // number back at any stage.
    it('names the stage it stands at', () => {
        expect(unitRow('0000000017', [state({ current_stage: 'welded' })])).toEqual({
            text: 'Зварено',
            reprintable: true,
            tone: 'done',
        });
    });

    it('a scrapped pack is still named, not hidden', () => {
        expect(unitRow('0000000017', [state({ current_stage: 'scrapped' })]).text).toBe('Списано');
    });
});

describe('the rows pair by serial', () => {
    it('so a shorter answer never shifts the words onto the wrong labels', () => {
        const answer = [
            state({ serial: '0000000019', current_stage: 'discarded' }),
            state({ serial: '0000000017' }),
        ];

        expect(unitRow('0000000017', answer).text).toBe('Не відскановано');
        expect(unitRow('0000000018', answer).text).toBe('Стерто назавжди');
        expect(unitRow('0000000019', answer).text).toBe('Викинуто');
    });
});

describe('the colour', () => {
    it('is named once, for the wall and the phone alike', () => {
        expect(Object.keys(UNIT_ROW_TONE).sort()).toEqual(['done', 'gone', 'idle']);
        for (const value of Object.values(UNIT_ROW_TONE)) expect(value).toBeTruthy();
    });
});
