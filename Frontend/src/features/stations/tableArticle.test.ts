import { beforeEach, describe, expect, it } from 'vitest';

import { lastAtTable, offerWhen, rememberArticle, rememberedArticle } from './tableArticle';
import { makeStationView } from './stationFixtures';

const NOW = new Date(2026, 9, 30, 16, 0);

describe('tableArticle', () => {
    beforeEach(() => window.localStorage.clear());

    it('names the day of an offer the way the floor says it', () => {
        expect(offerWhen(new Date(2026, 9, 30, 9, 5).toISOString(), NOW)).toBe('сьогодні 09:05');
        expect(offerWhen(new Date(2026, 9, 29, 14, 50).toISOString(), NOW)).toBe('вчора 14:50');
        expect(offerWhen(new Date(2026, 9, 28, 14, 50).toISOString(), NOW)).toBe('28.10 14:50');
    });

    it('offers the newer of the server’s fact and the page’s own run', () => {
        const view = makeStationView(
            { code: 'asm_1', station_kind: 'assembly' },
            {
                table_last_battery: {
                    id: 7,
                    name: '13S4P Ebike',
                    display_name: null,
                    at: '2026-10-30T10:00:00+02:00',
                },
            },
        );
        expect(lastAtTable('asm_1', view)?.id).toBe(7);

        rememberArticle('asm_1', {
            id: 9,
            name: '16S2P Scooter',
            displayName: null,
            at: '2026-10-30T11:00:00+02:00',
        });
        expect(lastAtTable('asm_1', view)?.id).toBe(9);

        rememberArticle('asm_1', {
            id: 9,
            name: '16S2P Scooter',
            displayName: null,
            at: '2026-10-30T09:00:00+02:00',
        });
        expect(lastAtTable('asm_1', view)?.id).toBe(7);
    });

    it('keeps one memory per table and ignores a store it cannot read', () => {
        rememberArticle('asm_1', { id: 9, name: '16S2P Scooter', displayName: null, at: 'x' });
        expect(rememberedArticle('asm_2')).toBeNull();
        window.localStorage.setItem('station.lastArticle.asm_2', '{not json');
        expect(rememberedArticle('asm_2')).toBeNull();
    });
});
