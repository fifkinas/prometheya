import { describe, expect, it } from 'vitest';

import { order, orderItem } from '@/test/orders';

import {
    archivedWords,
    cancelledWhy,
    closedHow,
    endedWords,
    madeWords,
    periodRange,
    sentWords,
    whenWho,
} from './closedWords';

const plain = (text: string) => text.replace(/\u00a0/g, ' ');
const AT = '2026-12-14T12:20:00+00:00';

describe('How a shipped order was closed («ЗВ-9»)', () => {
    it('all of it, or by hand with the reason and what stayed', () => {
        expect(closedHow(order({ status: 'shipped' }))).toEqual({
            text: 'відвантажено все',
            tone: 'success',
            short: null,
        });
        const short = closedHow(
            order({
                status: 'shipped',
                closed_short: true,
                close_reason: 'решту не чекає',
                unsent: [{ item_id: 4, article: 'PRO-3S4P', quantity: 1090 }],
            }),
        );
        expect({ ...short, short: plain(short.short ?? '') }).toEqual({
            text: 'закрито вручну: решту не чекає',
            tone: 'ink',
            short: 'не відвантажено 1 090',
        });
    });

    it('counts what left and what was made out of the order', () => {
        const items = [orderItem({ quantity: 2010, shipped: 1920, ready: 1950 })];
        expect(plain(sentWords(order({ total: 2010, items })))).toBe('1 920 з 2 010');
        expect(plain(madeWords(order({ total: 2010, items })))).toBe('1 950 з 2 010');
    });
});

describe('Why an order was cancelled', () => {
    it('says a listed kind once, and what was typed beside it', () => {
        expect(
            cancelledWhy(order({ cancel_kind: 'mistake', cancel_reason: 'Помилка при введенні' })),
        ).toEqual({ kind: 'Помилка при введенні', reason: '' });
        expect(cancelledWhy(order({ cancel_kind: 'other', cancel_reason: 'на рік' }))).toEqual({
            kind: 'Інше',
            reason: 'на рік',
        });
        // Cancelled before the kinds: the reason alone.
        expect(cancelledWhy(order({ cancel_reason: 'передумали' }))).toEqual({
            kind: null,
            reason: 'передумали',
        });
    });
});

describe('The archive', () => {
    it('says how the order ended, when, and who put it there', () => {
        expect(endedWords(order({ status: 'shipped', shipped_at: AT }))).toBe(
            'відвантажено все 14.12.2026',
        );
        expect(
            endedWords(
                order({
                    status: 'cancelled',
                    cancelled_at: AT,
                    cancel_kind: 'mistake',
                    cancel_reason: 'Помилка при введенні',
                }),
            ),
        ).toBe('Помилка при введенні, 14.12.2026');
        expect(archivedWords(order({ archived_at: AT, archived_by_name: 'Мельник Олег' }))).toBe(
            'в архіві з 14.12.2026, Мельник Олег',
        );
    });

    it('leaves out what an older server does not send', () => {
        expect(archivedWords(order())).toBe('в архіві');
        expect(whenWho(null, 'Мельник Олег')).toBe('Мельник Олег');
    });
});

describe('The period', () => {
    const none = { from: null, to: null };
    it('ends today and counts whole days', () => {
        expect(periodRange({ period: 'week', ...none }, '2026-12-14')).toEqual({
            date_from: '2026-12-08',
            date_to: '2026-12-14',
        });
        expect(periodRange({ period: 'all', ...none }, '2026-12-14')).toEqual({});
        expect(
            periodRange({ period: 'custom', from: '2026-12-01', to: null }, '2026-12-14'),
        ).toEqual({ date_from: '2026-12-01' });
    });
});
