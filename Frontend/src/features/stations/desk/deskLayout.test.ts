import { describe, expect, it } from 'vitest';

import type { BoundWorker } from '@/api/production.api';
import { makeStationView } from '../stationFixtures';
import { ASSEMBLY_DESK_ON, deskApplies } from './deskLayout';

/**
 * «Р-27z-8»: the owner switched the assembly desk off on 21.12.2026 - an
 * assembly table draws today's frame again. This pins the shipped value, so
 * the desk never comes back by an unnoticed edit.
 */

const held: BoundWorker = {
    seat_id: 1051,
    worker_id: 51,
    full_name: 'Тестовенко Андрій',
    post_label: 'Збиральник',
    photo_version: null,
    bound_at: '2026-12-21T06:02:00+00:00',
};

const assembly = makeStationView(
    { code: 'asm_1', station_kind: 'assembly', label_uk: 'Збирання 1' },
    { binding: held },
);

describe('the assembly desk switch («Р-27z-8»)', () => {
    it('ships off', () => {
        expect(ASSEMBLY_DESK_ON).toBe(false);
    });

    it('keeps today’s frame on a held assembly table lying on its side', () => {
        expect(deskApplies(assembly, true, ASSEMBLY_DESK_ON)).toBe(false);
    });

    it('still draws the desk when the switch is on', () => {
        expect(deskApplies(assembly, true, true)).toBe(true);
        expect(deskApplies(assembly, false, true)).toBe(false);
    });
});
