import { describe, expect, it } from 'vitest';

import type { RegisterTruck, VoidedLine } from '@/api/shipments.api';

import { defaultPeriodWords, historyLines, registerRange, truckLines } from './registerWords';

const row = (over: Partial<VoidedLine>): VoidedLine => ({
    shipment_id: 1,
    item_id: 1,
    battery_id: 3,
    article: 'PRO-3S4P',
    quantity: 1920,
    voided_at: '2026-12-15T10:05:00+02:00',
    voided_by_name: 'Мельник Олег',
    void_reason: 'Виправлення: перерахували',
    ...over,
});
/** The thousands stand apart by a non-breaking space. */
const plain = (text: string) => text.replace(/\s/g, ' ');
const truck = (over: Partial<RegisterTruck>): RegisterTruck => ({
    id: 1,
    number: 1,
    sent_at: '2026-12-14T13:52:00+02:00',
    sent_by_name: 'Мельник Олег',
    note: null,
    waybill_number: null,
    scans: 0,
    rows: [{ ...row({}), quantity: 1900 }],
    voided_rows: [row({})],
    total: 1900,
    voided: false,
    order: { id: 4, order_number: null, customer: 'А', external_number: null, status: 'placed' },
    ...over,
});

describe('The register in words («ЗВ-10»)', () => {
    it('reads the periods: the first look asks no day, «Весь час» asks from the first day', () => {
        const none = { from: null, to: null };
        expect(registerRange({ period: 'today', ...none }, '2026-12-14')).toEqual({
            date_from: '2026-12-14',
            date_to: '2026-12-14',
        });
        expect(registerRange({ period: 'recent', ...none }, '2026-12-14')).toEqual({});
        expect(registerRange({ period: 'all', ...none }, '2026-12-14')).toEqual({
            date_from: '2000-01-01',
        });
        expect(
            defaultPeriodWords({ period_default: false, date_from: '2026-12-01' }, '2026-12-14'),
        ).toBeNull();
    });

    it('a corrected count says what it was; the truck carries the new one', () => {
        const said = historyLines(truck({}));
        expect(said.map(plain)).toEqual([
            'було 1 920, виправлено 15.12 о 10:05, Мельник Олег: перерахували',
        ]);
        expect(truckLines(truck({}))[0]?.was).toBe(1900);
    });

    it('a truck corrected and then cancelled is counted once', () => {
        const off = truck({
            rows: [],
            voided: true,
            total: 0,
            voided_rows: [row({}), row({ quantity: 1900, void_reason: 'не та машина' })],
        });
        expect(truckLines(off).map((line) => line.was)).toEqual([1900]);
        expect(historyLines(off)[1]).toBe('скасовано 15.12 о 10:05, Мельник Олег: не та машина');
    });
});
