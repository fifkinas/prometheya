import { describe, expect, it } from 'vitest';

import { REFUSALS_UNAVAILABLE, refusalBreakdown, refusalLine } from './refusals';

describe('refusalBreakdown', () => {
    it('names the most frequent class first', () => {
        expect(refusalBreakdown({ badge: 1, duplicate: 3, stage: 2 })).toBe(
            'дублікат 3, не той етап 2, бейдж не діє 1',
        );
    });

    it("breaks a tie in the server's order", () => {
        expect(refusalBreakdown({ rate: 2, label: 2, defect: 2 })).toBe(
            'у браку або списаний 2, хибний номер 2, забагато сканів 2',
        );
    });

    it('counts a class it does not know as «інше» and drops a zero', () => {
        expect(refusalBreakdown({ other: 1, newer: 2, table: 0 })).toBe('інше 3');
    });
});

describe('refusalLine', () => {
    it("is today's count with its classes", () => {
        expect(
            refusalLine({
                available: true,
                total: 6,
                by_reason: { duplicate: 3, stage: 2, badge: 1 },
            }),
        ).toEqual({
            text: 'відмов сьогодні: 6 — дублікат 3, не той етап 2, бейдж не діє 1',
            unavailable: false,
        });
    });

    it('says nothing for a quiet table or a server that sends no count', () => {
        expect(refusalLine({ available: true, total: 0, by_reason: {} })).toBeNull();
        expect(refusalLine(null)).toBeNull();
        expect(refusalLine(undefined)).toBeNull();
    });

    it('says Redis could not answer instead of drawing a zero', () => {
        expect(refusalLine({ available: false })).toEqual({
            text: REFUSALS_UNAVAILABLE,
            unavailable: true,
        });
    });
});
