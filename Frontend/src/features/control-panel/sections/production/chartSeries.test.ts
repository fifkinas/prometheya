import { describe, expect, it } from 'vitest';

import type { ProductionCharts } from '@/api/productionCharts.api';

import { chartColor, outputSpec } from './chartSeries';

/**
 * «ЗВ-2a»: a chart series that IS a stage takes the stage's token, so
 * «Виготовлено по днях за етапами» paints assembly violet, welding blue,
 * soldering amber and «ВТК: готово» green — the colours of the order's bar.
 * Until then the four took the chart slots 1–4; a chart of people, causes
 * or refusal reasons keeps the slots.
 */
describe('the stage series of «Графіки»', () => {
    const charts = {
        output_by_day: [{ date: '2026-11-14', assembled: 5, welded: 4, soldered: 3, tested_ok: 2 }],
    } as unknown as ProductionCharts;

    it('take the stage tokens, not the chart slots', () => {
        const spec = outputSpec(charts);
        expect(spec?.series.map((s) => [s.key, s.color])).toEqual([
            ['assembled', 'var(--color-stage-assembled)'],
            ['welded', 'var(--color-stage-welded)'],
            ['soldered', 'var(--color-stage-soldered)'],
            ['tested_ok', 'var(--color-stage-ready)'],
        ]);
    });

    it('leave the slots to the series that are not stages', () => {
        expect(chartColor(0)).toBe('var(--p-chart-1)');
        expect(chartColor(9)).toBe('var(--p-chart-1)');
    });
});
