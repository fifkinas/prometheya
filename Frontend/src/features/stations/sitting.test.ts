import { describe, expect, it } from 'vitest';

import { scanOfSitting, sittingKey } from './sitting';
import { makeScanResult } from './stationFixtures';
import { surnameOf } from './useTightBox';

const BINDING = {
    worker_id: 51,
    full_name: 'Тестовенко Андрій',
    post_label: 'Збиральник',
    photo_version: null,
    bound_at: '2026-11-28T15:15:00+00:00',
};

function scanBy(workerId: number, at: string) {
    const { event } = makeScanResult('0000014430', 'assembled');
    return { ...event, worker_id: workerId, scanned_at: at };
}

describe('the sitting («Р-27r»)', () => {
    it('is the person and the moment they sat; a free table has none', () => {
        expect(sittingKey({ binding: BINDING })).toBe('51@2026-11-28T15:15:00+00:00');
        expect(sittingKey({ binding: null })).toBe('');
    });

    it('owns the last scan only when the person sitting made it during this sitting', () => {
        const mine = scanBy(51, '2026-11-28T15:16:00+00:00');
        expect(scanOfSitting({ binding: BINDING, last_scan: mine })).toBe(mine);
        // Somebody else's pack, or this person's from before they sat down.
        expect(
            scanOfSitting({ binding: BINDING, last_scan: scanBy(52, '2026-11-28T15:16:00Z') }),
        ).toBeNull();
        expect(
            scanOfSitting({ binding: BINDING, last_scan: scanBy(51, '2026-11-28T15:14:59Z') }),
        ).toBeNull();
        // A free table shows no person's pack at all.
        expect(scanOfSitting({ binding: null, last_scan: mine })).toBeNull();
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
