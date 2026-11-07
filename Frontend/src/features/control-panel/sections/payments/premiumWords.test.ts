import { describe, expect, it } from 'vitest';

import { footerLine, payLabel, receiptStatus } from './premiumWords';
import type { PremiumReceipt } from '@/api/premium.api';

// The money formatter's bytes: a hard space inside the groups and before the
// sign, a true minus before a negative.
const NBSP = ' ';
const MINUS = '−';

const receipt = (over: Partial<PremiumReceipt> = {}): PremiumReceipt => ({
    id: 1,
    worker_id: 7,
    full_name: 'Іваненко Петро',
    date_from: '2026-11-01',
    date_to: '2026-11-07',
    span: '01–07.11',
    base_amount: '1240.00',
    coefficient: '1.30',
    amount: '1612.00',
    percent: '108.4',
    days_count: 5,
    paid_at: '2026-11-08T17:05:00+02:00',
    paid_by: 'Директор Тест',
    voided_at: null,
    voided_by: null,
    void_reason: null,
    note: null,
    live: true,
    ...over,
});

describe('the premium footer, out of the strings the server sends', () => {
    it('writes the owner example line', () => {
        expect(
            footerLine({
                span: '01–07.11',
                percent: '108.4',
                base: '1240.00',
                coefficient: '1.30',
                amount: '1612.00',
            }),
        ).toBe(
            `Період 01–07.11: 108,4 % · база +1${NBSP}240${NBSP}₴ · × 1,30 = 1${NBSP}612${NBSP}₴`,
        );
    });

    it('stops at the base below the gate, where there is no premium', () => {
        expect(
            footerLine({
                span: '01–07.11',
                percent: '97.0',
                base: '-430.00',
                coefficient: '1.30',
                amount: null,
            }),
        ).toBe(`Період 01–07.11: 97,0 % · база ${MINUS}430${NBSP}₴`);
    });

    it('says nothing without a counted day', () => {
        expect(
            footerLine({ span: null, percent: null, base: '0', coefficient: '1.30', amount: null }),
        ).toBeNull();
    });
});

describe('the pay button names its sum only when it may pay', () => {
    it('names the premium', () => {
        expect(payLabel({ payable: true, amount: '1612.00' })).toBe(
            `Виплатити премію 1${NBSP}612${NBSP}₴`,
        );
    });

    it('is the bare verb when the period cannot be paid', () => {
        expect(payLabel({ payable: false, amount: '1612.00' })).toBe('Виплатити премію');
    });
});

describe('a receipt says when and by whom', () => {
    it('reads paid', () => {
        expect(receiptStatus(receipt())).toBe('виплачено 08.11, Директор Тест');
    });

    it('reads voided with its reason', () => {
        expect(
            receiptStatus(
                receipt({
                    live: false,
                    voided_at: '2026-11-09T09:00:00+02:00',
                    voided_by: 'Бухгалтер Тест',
                    void_reason: 'не той період',
                }),
            ),
        ).toBe('анульовано 09.11, Бухгалтер Тест: не той період');
    });
});
