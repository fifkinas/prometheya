import { describe, expect, it } from 'vitest';

import { WhyCodeSchema, type WhyCode } from '@/api/orderInsight.api';

import { blockWhy, normWhy, tempoWhy, type InsightBlock } from './whyWords';

/** The codes `services/order_insight.py` sends, each where it sends it. */
const SENT: [InsightBlock, WhyCode][] = [
    ['orders', 'not_ordered'],
    ['tempo', 'no_scans'],
    ['scrap', 'no_scrap'],
    ['stock', 'no_bom'],
    ['people', 'no_scans'],
    ['people', 'no_right'],
];

describe('Why a block is empty («ЗВ-14»)', () => {
    it('every code of every block has words of its own', () => {
        const said = SENT.map(([block, why]) => blockWhy(block, why));
        expect(said).not.toContain(blockWhy('made', null));
        expect(new Set(said).size).toBe(SENT.length);
        expect(blockWhy('stock', 'no_bom')).toBe(
            'у картці немає списку комплектуючих. З ним тут буде видно, на скільки виробів вистачить складу.',
        );
    });

    it('an unknown reason never leaves the place empty', () => {
        expect(blockWhy('scrap', null)).toBe('даних ще немає.');
        expect(blockWhy('scrap', 'sent_by_a_newer_server' as WhyCode)).toBe('даних ще немає.');
        expect(tempoWhy('no_right')).toBe('даних ще немає.');
        expect(normWhy('no_right')).toBe('даних ще немає.');
    });

    it('a stage says why it has no tempo and why it has no norm', () => {
        expect([tempoWhy('few_scans'), tempoWhy('no_scans'), tempoWhy(null)]).toEqual([
            'замало сканів',
            'не сканують',
            null,
        ]);
        expect([normWhy('no_norm'), normWhy('norm_hidden'), normWhy(null)]).toEqual([
            'не задано',
            'бачить завод',
            null,
        ]);
    });

    it('no sentence carries a long dash', () => {
        for (const block of ['orders', 'tempo', 'made', 'scrap', 'stock', 'people'] as const) {
            for (const why of WhyCodeSchema.options) {
                expect(blockWhy(block, why)).not.toMatch(/[—–]|--/);
            }
        }
    });
});
