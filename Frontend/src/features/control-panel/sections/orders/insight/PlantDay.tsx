import { useId, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronDown, X } from 'lucide-react';

import type { Trend, TrendPeriod } from '@/api/orderInsight.api';
import { Button, LoadFailed, Skeleton } from '@/components/ui';
import { trendQuery } from '@/features/panel/queries/orderInsight';
import { stationErrorText } from '@/features/stations/stationErrors';

import { chartColor } from '../../production/chartSeries';
import { kyivClock, kyivISODate } from '../../production/kyivClock';
import { pieces } from '../words';
import { DAY_AGAINST } from './dayAgainst';
import { TREND_TINT } from './trendTint';
import { trendRow, trendWords } from './trendWords';

const NOW = chartColor(0);
const PERIODS: readonly TrendPeriod[] = ['day', 'week', 'month'];

const ROW =
    '@2xl:grid @2xl:grid-cols-[minmax(0,14rem)_minmax(6rem,1fr)_4.5rem_5.5rem_8.5rem] @2xl:gap-x-5';

/** The two bars of one period: this far now, and this far the time before. */
function Bars({ now, was }: { now: number; was: number }) {
    const most = Math.max(now, was, 1);
    return (
        <span aria-hidden="true" className="flex flex-col gap-1 py-1">
            <span
                className="block h-2.5 rounded-xs"
                style={{ width: `${(now / most) * 100}%`, background: NOW }}
            />
            <span
                className="block h-2.5 rounded-xs bg-ink-subtle"
                style={{ width: `${(was / most) * 100}%` }}
            />
        </span>
    );
}

/** One period against the one before it, cut at the same moment. */
function PeriodRow({ period }: { period: TrendPeriod }) {
    const read = useQuery(trendQuery(period));
    if (!read.data) {
        return read.isError ? (
            <LoadFailed
                text={`Порівняння не завантажилось: ${stationErrorText(read.error)}`}
                onRetry={() => void read.refetch()}
                busy={read.isFetching}
            />
        ) : (
            <Skeleton lines={2} className="h-[64px]" />
        );
    }
    const { spans } = read.data;
    const row = trendRow(read.data, { against: DAY_AGAINST, today: kyivISODate(spans.now.to) });
    const { change } = row;
    const none = row.now === 0 ? 'ще не робили' : 'порівняти нема з чим';
    return (
        <div
            role="row"
            className={`flex flex-col gap-1 border-b border-line py-3 text-sm last:border-b-0 ${ROW}`}
        >
            <span role="rowheader" className="min-w-0">
                <span className="block font-semibold text-ink">{row.label}</span>
                <span className="block text-ink-muted">{row.against}</span>
            </span>
            <span role="cell">
                <Bars now={row.now} was={row.was ?? 0} />
            </span>
            <span role="cell" className="tabular-nums @2xl:text-right">
                <span className="font-semibold text-ink @2xl:block">{pieces(row.now)}</span>
                {row.was !== null && (
                    <span className="text-ink-muted @2xl:block">
                        <span className="@2xl:hidden"> зараз, раніше </span>
                        {pieces(row.was)}
                    </span>
                )}
            </span>
            <span role="cell" className="@2xl:text-right">
                {change ? (
                    <span
                        title={change.spoken}
                        className={`font-semibold ${TREND_TINT[change.direction].text}`}
                    >
                        <span className="sr-only">{change.spoken}</span>
                        <span aria-hidden="true">{change.text}</span>
                    </span>
                ) : (
                    <span className="text-ink-muted">{none}</span>
                )}
            </span>
            <span role="cell" className="text-ink-muted tabular-nums @2xl:text-right">
                {row.whole && (
                    <>
                        <span className="@2xl:hidden">Весь попередній </span>
                        {row.whole}
                    </>
                )}
            </span>
        </div>
    );
}

/**
 * «Завод сьогодні» over the board («ЗВ-13»), and the day, the week and the
 * month under it. Every comparison stops at the same moment of the period
 * before, and the line says which: a half of a day is never set against a
 * whole one.
 */
export function PlantDay({ day }: { day: Trend }) {
    const [open, setOpen] = useState(false);
    const panel = useId();
    const { main, sub, direction, spoken } = trendWords(day.plant, {
        period: 'day',
        against: DAY_AGAINST,
        today: kyivISODate(day.spans.now.to),
    });
    const clock = kyivClock(day.spans.now.to);
    const tint = TREND_TINT[direction];
    return (
        <div className="flex min-w-0 flex-col gap-3">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-ink">
                <span>Завод сьогодні</span>
                <strong className="text-lg font-bold tabular-nums">
                    {day.plant.now === 0 ? 'ще не робив' : main}
                </strong>
                {sub !== null && (
                    <span title={spoken} className={`rounded-md px-2 py-1 ${tint.box}`}>
                        <span className="sr-only">{spoken}</span>
                        <span
                            aria-hidden="true"
                            className={`${direction === 'none' ? '' : 'font-semibold'} ${tint.text}`}
                        >
                            {sub}
                        </span>
                    </span>
                )}
                <button
                    type="button"
                    aria-expanded={open}
                    aria-controls={open ? panel : undefined}
                    onClick={() => setOpen((was) => !was)}
                    className="inline-flex min-h-11 items-center gap-2 text-left text-ink-muted hover:text-ink md:min-h-8"
                >
                    Порівняння на ту саму годину, {clock}
                    <ChevronDown
                        size={16}
                        aria-hidden="true"
                        className={`shrink-0 ${open ? 'rotate-180' : ''}`}
                    />
                </button>
            </div>
            {open && (
                <section
                    id={panel}
                    aria-label="Скільки зробив завод"
                    className="@container w-full max-w-3xl rounded-lg border border-line-strong bg-surface-raised p-4"
                >
                    <div className="flex items-start justify-between gap-3">
                        <div>
                            <h3 className="m-0 text-base font-semibold text-ink">
                                Скільки зробив завод
                            </h3>
                            <p className="m-0 text-sm text-ink-muted">
                                Порівнюємо на ту саму годину, {clock}. Рахуємо вироби, готові для
                                свого замовлення.
                            </p>
                        </div>
                        <Button
                            variant="ghost"
                            size="sm"
                            aria-label="Закрити порівняння"
                            onClick={() => setOpen(false)}
                        >
                            <X size={18} aria-hidden="true" />
                        </Button>
                    </div>
                    <div role="table" aria-label="Скільки зробив завод" className="mt-2">
                        <div
                            role="row"
                            className={`hidden border-b border-line pb-2 text-sm font-semibold text-ink-muted ${ROW}`}
                        >
                            <span role="columnheader">Період</span>
                            <span role="columnheader">
                                <span className="sr-only">Смуги</span>
                            </span>
                            <span role="columnheader" className="text-right">
                                Штук
                            </span>
                            <span role="columnheader" className="text-right">
                                Різниця
                            </span>
                            <span role="columnheader" className="text-right">
                                Весь попередній
                            </span>
                        </div>
                        {PERIODS.map((period) => (
                            <PeriodRow key={period} period={period} />
                        ))}
                    </div>
                    <p className="m-0 mt-3 flex flex-wrap gap-x-5 gap-y-1 text-sm text-ink-muted">
                        <span className="flex items-center gap-2">
                            <span
                                aria-hidden="true"
                                className="h-2 w-3.5 rounded-full"
                                style={{ background: NOW }}
                            />
                            зараз
                        </span>
                        <span className="flex items-center gap-2">
                            <span
                                aria-hidden="true"
                                className="h-2 w-3.5 rounded-full bg-ink-subtle"
                            />
                            раніше, на ту саму годину
                        </span>
                    </p>
                </section>
            )}
        </div>
    );
}
