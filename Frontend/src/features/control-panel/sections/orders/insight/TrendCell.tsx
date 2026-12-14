import type { TrendCounts } from '@/api/orderInsight.api';

import { DAY_AGAINST } from './dayAgainst';
import { TREND_TINT } from './trendTint';
import { trendWords } from './trendWords';

/**
 * «Сьогодні» of a row («ЗВ-13»): the packs made so far, and under them the
 * comparison with its arrow. Read aloud it is one sentence with «більше» or
 * «менше» in it; a row nobody has touched draws no box at all.
 */
export function TrendCell({ counts, day }: { counts: TrendCounts; day: string }) {
    const view = { period: 'day', against: DAY_AGAINST, today: day } as const;
    // The date stands once, over the table; the cell names the weekday alone.
    const { main, sub, direction } = trendWords(counts, { ...view, brief: true });
    const { spoken } = trendWords(counts, view);
    const tint = TREND_TINT[direction];
    return (
        <span
            title={spoken}
            className={
                sub === null
                    ? 'text-sm text-ink-muted'
                    : `inline-flex flex-col rounded-md px-2 py-1 tabular-nums ${tint.box}`
            }
        >
            <span className="sr-only">{spoken}</span>
            <span aria-hidden="true" className={sub === null ? '' : 'font-semibold text-ink'}>
                {main}
            </span>
            {sub !== null && (
                <span
                    aria-hidden="true"
                    className={`text-xs ${direction === 'none' ? '' : 'font-semibold'} ${tint.text}`}
                >
                    {sub}
                </span>
            )}
        </span>
    );
}
