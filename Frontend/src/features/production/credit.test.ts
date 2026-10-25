import { describe, expect, it } from 'vitest';

import { creditLineText, creditTitle, creditTotal, signed } from './credit';

// «КЯ-3»: the figures the board and the phone draw from the server's net count.
describe('the net count as the board draws it', () => {
    const credit = { assembly: 0, welding: -1, soldering: 2, testing: 0, redos: 1, debits: 1 };

    it('sums the four tasks and nothing else', () => {
        expect(creditTotal(credit)).toBe(1);
    });

    it('writes a minus as a minus, not a hyphen', () => {
        expect(signed(-1)).toBe('−1');
        expect(signed(0)).toBe('0');
        expect(signed(3)).toBe('3');
    });

    it('names each task that moved and the redos and debits inside the figure', () => {
        expect(creditTitle(credit)).toBe(
            'Перші сканування і переробки, мінус знайдений за день брак у роботі цієї людини: Зварювання −1 · Паяння 2 · переробка +1 · брак −1',
        );
    });
});

describe('the phone’s two credit lines', () => {
    const line = {
        delta: -1,
        task: 'welding',
        serial: '0000012345',
        battery_name: 'ПА-48',
        pass_no: 1,
        made_at: '2026-10-24T06:00:00Z',
    };

    it('dates a debit by the day the defect was found, in Kyiv', () => {
        // 00:30 on the 26th in Kyiv (UTC+2 since the clocks went back on the 25th).
        expect(creditLineText({ ...line, kind: 'debit', at: '2026-10-25T22:30:00Z' })).toBe(
            'брак −1 (знайдено 26.10.2026)',
        );
    });

    it('calls a redo a redo', () => {
        expect(
            creditLineText({
                ...line,
                kind: 'redo',
                delta: 1,
                pass_no: 2,
                at: '2026-10-25T07:00:00Z',
            }),
        ).toBe('переробка +1');
    });
});
