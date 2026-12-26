import { describe, expect, it } from 'vitest';

import { scanOfSitting, sittingKey } from './sitting';
import { makeScanResult } from './stationFixtures';
import { surnameOf } from './useTightBox';

const BINDING = {
    seat_id: 1051,
    worker_id: 51,
    full_name: 'Тестовенко Андрій',
    post_label: 'Збиральник',
    photo_version: null,
    bound_at: '2026-11-28T15:15:00+00:00',
};

/** A hidden person as the wall gets him once his id is gone («Ж-15c»). */
const MASKED = { ...BINDING, seat_id: 1052, worker_id: null, full_name: 'приховано' };

function scanOf(seatId: number | null | undefined, workerId: number | null = 51) {
    const { event } = makeScanResult('0000014430', 'assembled');
    return { ...event, worker_id: workerId, seat_id: seatId };
}

describe('the sitting («Р-27r»)', () => {
    it('is the seat itself, whoever sits; a free table has none', () => {
        expect(sittingKey({ binding: BINDING })).toBe('1051');
        expect(sittingKey({ binding: MASKED })).toBe('1052');
        // The same person who sat down again is a new sitting.
        expect(sittingKey({ binding: { ...BINDING, seat_id: 1053 } })).toBe('1053');
        expect(sittingKey({ binding: null })).toBe('');
    });

    it('owns the last scan only when the server says it is of this sitting', () => {
        const mine = scanOf(1051);
        expect(scanOfSitting({ binding: BINDING, last_scan: mine })).toBe(mine);
        // Somebody else's pack, or this person's from before they sat down:
        // the server names no sitting, or another one.
        expect(scanOfSitting({ binding: BINDING, last_scan: scanOf(null) })).toBeNull();
        expect(scanOfSitting({ binding: BINDING, last_scan: scanOf(1050) })).toBeNull();
        expect(scanOfSitting({ binding: BINDING, last_scan: scanOf(undefined) })).toBeNull();
        // A free table shows no person's pack at all.
        expect(scanOfSitting({ binding: null, last_scan: mine })).toBeNull();
        expect(scanOfSitting({ binding: null, last_scan: scanOf(null) })).toBeNull();
    });

    it('knows a masked sitter’s own pack, and never takes another’s for it', () => {
        const his = scanOf(1052, null);
        expect(scanOfSitting({ binding: MASKED, last_scan: his })).toBe(his);
        expect(scanOfSitting({ binding: MASKED, last_scan: scanOf(null, null) })).toBeNull();
    });
});

describe('surnameOf («Р-27s»)', () => {
    it('keeps the first word of «Прізвище Ім’я По батькові», a hyphenated one whole', () => {
        expect(surnameOf('Довгопрізвищенко-Тестовенко Олександр Вікторович')).toBe(
            'Довгопрізвищенко-Тестовенко',
        );
        expect(surnameOf('  Пробна  Ганна ')).toBe('Пробна');
    });
});
