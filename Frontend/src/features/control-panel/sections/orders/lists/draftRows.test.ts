import { describe, expect, it } from 'vitest';

import type { DraftRow } from '@/api/orderDrafts.api';

import type { LocalDraft } from '../form/draftStore';
import { draftRows, itemLines } from './draftRows';

const row = (token: string, updated_at: string): DraftRow => ({
    token,
    updated_at,
    customer: 'ВІМСАП',
    items: 'PRO-8S4P × 1 500, PRO-6S3P',
    total: 1500,
    due: null,
});
const copy = (token: string, saved_at: string, reason: string | null = null): LocalDraft => ({
    payload: {
        token,
        customer: 'ВІМСАП, Дніпро',
        external_number: '',
        due: '2027-01-31',
        note: '',
        lines: [
            {
                battery_id: 3,
                article: 'PRO-3S6P',
                display_name: null,
                color: null,
                media: null,
                quantity: '1 400',
                made: 0,
            },
        ],
        files: 0,
        saved_at,
    },
    state: reason === null ? 'waiting' : 'refused',
    reason,
});

describe('The rows of «Чернетки» («ЗВ-8»)', () => {
    it('reads the articles back out of the server line, a line without a count included', () => {
        expect(itemLines('PRO-8S4P × 1 500, PRO-6S3P')).toEqual([
            { article: 'PRO-8S4P', quantity: '1 500' },
            { article: 'PRO-6S3P', quantity: undefined },
        ]);
        expect(itemLines('')).toEqual([]);
    });

    it('shows this browser only where it holds a later text or the only one', () => {
        const rows = draftRows(
            [row('older', '2026-12-14T09:00:00Z'), row('newer', '2026-12-14T12:00:00Z')],
            [
                copy('older', '2026-12-14T10:00:00Z'),
                copy('newer', '2026-12-14T11:00:00Z'),
                copy('only', '2026-12-14T08:00:00Z', 'Забагато рядків'),
            ],
        );
        expect(
            rows.map(({ token, stored, only, refusal }) => [token, stored, only, refusal]),
        ).toEqual([
            ['newer', true, false, null],
            ['older', true, true, null],
            ['only', false, true, 'Забагато рядків'],
        ]);
        expect(rows[1]).toMatchObject({ total: 1400, due: '2027-01-31' });
    });
});
