import { describe, expect, it } from 'vitest';

import type { StationDay, StationDayRow, StationOrder } from '@/api/production.api';

import type { RunSubject } from '../runSubject';
import {
    confirmLeft,
    dayFigure,
    dayRowWords,
    defectWords,
    deskCheckRows,
    feedRange,
    moreOrders,
    normLines,
    NOTHING_YET,
    orderLeftLine,
    orderRowLine,
    pageRange,
    printedOrdersLine,
    printWords,
} from './deskText';

const DAY: StationDay = {
    percent: null,
    runs: [],
    remaining: null,
    norm_missing: true,
    norm: null,
    done: null,
    article: null,
    tempo_seconds: null,
    assembled: 0,
};

function row(over: Partial<StationDayRow>): StationDayRow {
    return {
        at: '2026-12-17T09:52:00+00:00',
        until: null,
        kind: 'run',
        table_code: 'asm_1',
        other_table: false,
        count: null,
        article: null,
        battery_name: null,
        first_number: null,
        last_number: null,
        reason: null,
        ...over,
    };
}

const LONG_DASH = new RegExp(`[${String.fromCharCode(0x2013, 0x2014)}]`);

describe('the desk day block (P-217 W0, W7)', () => {
    it('says the zero state in words, never «0»', () => {
        expect(dayFigure(DAY)).toEqual({ zero: NOTHING_YET });
    });

    it('draws no figure from a server without the field', () => {
        expect(dayFigure({ ...DAY, assembled: undefined })).toBeNull();
        expect(dayFigure({ ...DAY, assembled: null })).toBeNull();
        expect(dayFigure(null)).toBeNull();
    });

    it('counts what the person assembled today', () => {
        expect(dayFigure({ ...DAY, assembled: 1110 })).toEqual({
            value: (1110).toLocaleString('uk-UA'),
            words: 'зібрано сьогодні',
        });
    });

    it('W0: no percent and no «До норми» while the server sends no percent', () => {
        expect(normLines(DAY)).toBeNull();
    });

    it('the norm lights up by itself the day a percent comes', () => {
        const lines = normLines({
            ...DAY,
            percent: 74,
            remaining: { count: 390, article: 'X', percent_left: 26 },
        });
        expect(lines).toEqual({ percent: 74, text: '74 % норми', left: 'До норми 390 шт' });
    });
});

describe('the rows of «Мій день» (P-217 W8)', () => {
    it('a print names its numbers as a range, short, with the article and the count', () => {
        expect(
            dayRowWords(
                row({
                    kind: 'run',
                    count: 20,
                    article: 'PRO-8S4P-21700-EVE50E-01',
                    battery_name: 'Самокат',
                    first_number: '0000002873',
                    last_number: '0000002892',
                }),
            ),
        ).toMatchObject({
            what: 'Друк № 2873-2892',
            detail: 'PRO-8S4P-21700-EVE50E-01',
            amount: '20 етикеток',
        });
    });

    it('assembled packs, a defect with and without its reason', () => {
        expect(dayRowWords(row({ kind: 'scans', count: 3, article: 'A-1' }))).toMatchObject({
            what: 'Зібрано',
            detail: 'A-1',
            amount: '3 шт',
        });
        expect(
            dayRowWords(
                row({ kind: 'defect', first_number: '0000002808', reason: 'Пошкоджений корпус' }),
            ),
        ).toMatchObject({ what: 'Брак № 2808', detail: 'Пошкоджений корпус' });
        expect(dayRowWords(row({ kind: 'defect', first_number: '0000002808' }))).toMatchObject({
            detail: 'без причини',
        });
    });

    it('a break counts its minutes; seats are said in words', () => {
        expect(
            dayRowWords(
                row({
                    kind: 'break',
                    at: '2026-12-17T08:15:00+00:00',
                    until: '2026-12-17T08:30:00+00:00',
                }),
            ),
        ).toMatchObject({ what: 'Перерва', amount: '15 хв' });
        expect(dayRowWords(row({ kind: 'seat_in' })).what).toBe('Вхід за стіл');
        expect(dayRowWords(row({ kind: 'seat_out' })).what).toBe('Стіл звільнено');
    });

    it('a row from another table names that table', () => {
        expect(
            dayRowWords(
                row({ kind: 'scans', other_table: true, table_code: 'asm_2', article: 'A' }),
            ).detail,
        ).toBe('A, стіл asm_2');
    });

    it('the time is Kyiv time', () => {
        expect(dayRowWords(row({ at: '2026-12-17T09:52:00+00:00' })).time).toBe('11:52');
    });

    it('counts the pages without a total', () => {
        expect(feedRange(0, 6)).toBe('1-6');
        expect(feedRange(6, 1)).toBe('7');
    });
});

describe('the desk words carry no long dash', () => {
    const ORDER: StationOrder = {
        id: 2,
        customer: 'ВІМСАП',
        external_number: null,
        due_date: '2026-12-31',
        stock: null,
        items: [
            {
                battery_id: 9,
                article: 'PRO-8S4P-21700-EVE50E-01',
                quantity: 20500,
                made: 2183,
                remaining: 18317,
                battery: null,
                fit_warning: null,
            },
        ],
    };
    const SUBJECT: RunSubject = {
        key: 'b9',
        batteryId: 9,
        name: 'PRO-8S4P-21700-EVE50E-01',
        displayName: null,
        cellCode: 'EVE50E',
        series: 8,
        parallel: 4,
        media: null,
        order: null,
    };

    it('in the order lines, the paging, the buttons and the ticks', () => {
        const words = [
            orderRowLine(ORDER),
            orderLeftLine(ORDER, ORDER.items[0]!),
            printedOrdersLine([1, 5]) ?? '',
            pageRange(1, 5, 8),
            moreOrders(3),
            printWords(10),
            confirmLeft(2),
            defectWords(null),
            defectWords('Інше'),
            ...deskCheckRows(SUBJECT),
        ];
        for (const text of words) expect(text).not.toMatch(LONG_DASH);
        expect(orderRowLine(ORDER)).toBe('Замовлення № 2, ВІМСАП, до 31.12');
        expect(deskCheckRows(SUBJECT)).toEqual([
            'Комірки на столі: EVE50E',
            'Холдер: 8S4P, 32 комірки',
        ]);
        expect(printWords(10)).toBe('Друкувати 10 етикеток');
        expect(confirmLeft(2)).toBe('Підтвердіть ще 2 пункти');
        expect(moreOrders(3)).toBe('Ще 3 замовлення');
    });
});
