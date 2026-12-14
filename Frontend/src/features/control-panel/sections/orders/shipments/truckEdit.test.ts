import { describe, expect, it } from 'vitest';

import type { OrderTruck } from '@/api/orders.api';
import type { RegisterTruck } from '@/api/shipments.api';
import { orderItem } from '@/test/orders';

import {
    changedRows,
    truckArticles,
    truckCap,
    truckChange,
    truckForm,
    truckOfOrder,
    typedCount,
    voidedWhy,
    type TruckForm,
} from './truckEdit';

const row = (over: Partial<RegisterTruck['rows'][number]> = {}) => ({
    shipment_id: 12,
    item_id: 4,
    battery_id: 9,
    article: 'PRO-3S4P',
    quantity: 1920,
    ...over,
});

const TRUCK: RegisterTruck = {
    id: 31,
    number: 2,
    // 13:55 in Kyiv, with seconds the form never shows.
    sent_at: '2026-12-14T11:55:33+00:00',
    sent_by_name: 'Керівник зміни',
    note: 'палети',
    waybill_number: null,
    scans: 0,
    rows: [row()],
    voided_rows: [],
    total: 1920,
    voided: false,
    order: {
        id: 4,
        order_number: 'ORD-00004',
        customer: 'ВІМСАП',
        external_number: null,
        status: 'placed',
    },
};

const form = (over: Partial<TruckForm> = {}): TruckForm => ({ ...truckForm(TRUCK), ...over });

describe('The truck as the form opens it', () => {
    it('is the truck, in the plant’s time, and nothing to send', () => {
        expect(form()).toMatchObject({
            day: '2026-12-14',
            time: '13:55',
            waybill: '',
            note: 'палети',
        });
        expect(truckChange(TRUCK, form())).toMatchObject({
            rows: [],
            timeChanged: false,
            needsReason: false,
            body: null,
        });
    });

    it('is one line an article, however many rows carry it', () => {
        const rows = [
            row({ quantity: 900 }),
            row({ shipment_id: 13, quantity: 1020 }),
            row({ battery_id: 5 }),
        ];
        expect(truckArticles({ rows }).map((line) => [line.battery_id, line.was])).toEqual([
            [9, 1920],
            [5, 1920],
        ]);
    });

    it('is the same truck read off the order’s page, its voided rows left out', () => {
        const line = {
            id: 12,
            item_id: 4,
            article: 'PRO-3S4P',
            quantity: 1920,
            shipped_at: TRUCK.sent_at,
            shipped_by_name: 'Керівник зміни',
            note: null,
            voided_at: null,
            voided_by_name: null,
            void_reason: null,
        };
        const own: OrderTruck = {
            id: 31,
            number: 2,
            sent_at: TRUCK.sent_at,
            sent_by_name: 'Керівник зміни',
            note: 'палети',
            waybill_number: null,
            waybill_by_name: null,
            waybill_at: null,
            voided: false,
            rows: [line, { ...line, id: 11, quantity: 1900, voided_at: TRUCK.sent_at }],
            files: [],
        };
        const edited = truckOfOrder(own, [orderItem({ item_id: 4, battery_id: 9 })]);
        expect(truckForm(edited)).toEqual(truckForm(TRUCK));
    });
});

describe('What changed', () => {
    it('reads a count as it is typed', () => {
        expect(['1 900', '1\u00a0900', '0', '', ' '].map(typedCount)).toEqual([
            1900,
            1900,
            0,
            null,
            null,
        ]);
    });

    it('is the articles with another count, the added one among them', () => {
        const articles = [
            ...truckArticles(TRUCK),
            { battery_id: 5, article: 'PRO-8S4P', was: 0 },
            { battery_id: 6, article: 'PRO-4S4P', was: 0 },
        ];
        expect(changedRows(articles, { 9: '1 900', 5: '60', 6: '0' })).toEqual([
            { battery_id: 9, article: 'PRO-3S4P', was: 1920, now: 1900 },
            { battery_id: 5, article: 'PRO-8S4P', was: 0, now: 60 },
        ]);
    });

    it('a count goes with a reason, and only what changed goes', () => {
        const typed = form({ counts: { 9: '1 900' } });
        expect(truckChange(TRUCK, typed)).toMatchObject({ needsReason: true, body: null });
        expect(truckChange(TRUCK, { ...typed, reason: ' перерахували ' }).body).toEqual({
            items: [{ battery_id: 9, count: 1900 }],
            reason: 'перерахували',
        });
    });

    it('the time goes as the plant’s own, to the minute, with a reason', () => {
        const typed = form({ time: '13:40', reason: 'раніше' });
        expect(truckChange(TRUCK, typed).body).toEqual({
            items: [],
            sent_at: '2026-12-14T13:40',
            reason: 'раніше',
        });
        expect(truckChange(TRUCK, form({ time: '' })).body).toBeNull();
    });

    it('the waybill and the note need no reason, and an emptied one is taken off', () => {
        expect(truckChange(TRUCK, form({ waybill: '20450812345678', note: ' ' })).body).toEqual({
            items: [],
            waybill_number: '20450812345678',
            note: null,
        });
        expect(truckChange(TRUCK, form({ note: ' палети ' })).body).toBeNull();
    });

    it('an empty field is no zero, and a truck of zeros is a cancellation', () => {
        expect(truckChange(TRUCK, form({ counts: { 9: '' }, reason: 'так' }))).toMatchObject({
            blank: [9],
            emptied: false,
            body: null,
        });
        expect(truckChange(TRUCK, form({ counts: { 9: '0' }, reason: 'так' }))).toMatchObject({
            blank: [],
            emptied: true,
            body: null,
        });
        // One article off, another left: that is a correction.
        const two = { ...TRUCK, rows: [row(), row({ battery_id: 5, quantity: 60 })] };
        const typed = { ...truckForm(two), reason: 'так' };
        typed.counts[5] = '0';
        expect(truckChange(two, typed).body).toEqual({
            items: [{ battery_id: 5, count: 0 }],
            reason: 'так',
        });
    });
});

describe('How much the truck can carry', () => {
    it('is what is on it and what the shelf and the order still let on', () => {
        expect(truckCap(1920, { sendable: 0, on_shelf: 0, remaining: 90 })).toBe(1920);
        expect(truckCap(1920, { sendable: 30, on_shelf: 30, remaining: 90 })).toBe(1950);
        expect(truckCap(0, { on_shelf: 500, remaining: 90 })).toBe(90);
        expect(truckCap(1920, undefined)).toBeNull();
    });
});

describe('A row crossed out', () => {
    it('was corrected, or its sending cancelled', () => {
        expect(voidedWhy({ void_reason: 'Виправлення: перерахували' })).toEqual({
            corrected: true,
            reason: 'перерахували',
        });
        expect(voidedWhy({ void_reason: 'не та машина' })).toEqual({
            corrected: false,
            reason: 'не та машина',
        });
        expect(voidedWhy({ void_reason: null })).toEqual({ corrected: false, reason: '' });
    });
});
