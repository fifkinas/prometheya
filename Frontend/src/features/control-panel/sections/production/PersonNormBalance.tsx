import { useQuery } from '@tanstack/react-query';

import { productionChartsApi, type PersonNormBalance as Balance } from '@/api/productionCharts.api';
import { productionKeys } from '@/api/queryKeys';
import { Skeleton } from '@/components/ui';
import { NORM_TASK_LABELS, balanceTone, signed } from '@/features/production/normBalance';
import { stationErrorText } from '@/features/stations/stationErrors';
import { daysBeforeISO, formatFullDate } from '@/lib/date';

import { CHART_DAYS, personChartSpec } from './chartSeries';
import { ChartTable, LazyChart } from './ChartsView';

const TONE_CLASS = { danger: 'text-danger', success: 'text-success', muted: 'text-ink-muted' };

/** «Баланс: −0,4 дня ≈ −9 шт PRO-6S3P · з 21.10.2026» — or why there is none. */
function BalanceLine({ balance }: { balance: Balance }) {
    if (balance.balance_days === null) {
        return (
            <p className="m-0 text-sm text-ink-muted">
                {balance.paid_days > 0
                    ? 'Усі дні з нормою за цей час оплачено — балансу немає.'
                    : 'За цей час днів з нормою не було.'}
            </p>
        );
    }
    return (
        <p className="m-0 text-sm text-ink">
            Баланс за неоплачені дні:{' '}
            <span className={`font-semibold ${TONE_CLASS[balanceTone(balance.balance_days)]}`}>
                {balance.text}
            </span>
            {balance.since && (
                <span className="text-ink-muted"> · з {formatFullDate(balance.since)}</span>
            )}
        </p>
    );
}

/** A day's work against its norm: «PRO-6S3P 18 / 20», the articles without a norm left out. */
function doneText(day: Balance['days'][number]): string {
    return day.tasks
        .flatMap((task) =>
            task.articles
                .filter((article) => article.norm !== null)
                .map((article) => `${article.battery_name} ${article.count} / ${article.norm}`),
        )
        .join(', ');
}

/**
 * «Баланс норми» in a person's card («КЯ-5», «КЯ-6»): the balance over the
 * card's range with the days it is made of, then the last thirty days as
 * bars. Every figure is `GET /production/people/{id}/norm-balance`; a paid
 * day is shown and marked, and does not count.
 */
export default function PersonNormBalance({
    workerId,
    start,
    end,
}: {
    workerId: number;
    start: string;
    end: string;
}) {
    const period = useQuery({
        queryKey: productionKeys.personNormBalance(workerId, start, end),
        queryFn: () => productionChartsApi.personNormBalance(workerId, start, end),
    });
    const chartStart = daysBeforeISO(end, CHART_DAYS - 1);
    const month = useQuery({
        queryKey: productionKeys.personNormBalance(workerId, chartStart, end),
        queryFn: () => productionChartsApi.personNormBalance(workerId, chartStart, end),
    });

    const failed = period.error ?? month.error;
    if (failed) {
        return (
            <p role="alert" className="m-0 text-sm font-semibold text-danger">
                {stationErrorText(failed)}
            </p>
        );
    }
    if (!period.data || !month.data) return <Skeleton lines={4} />;

    const data = period.data;
    const spec = personChartSpec(month.data, end);
    return (
        <section aria-label="Баланс норми" className="flex flex-col gap-3">
            <h3 className="m-0 text-sm font-semibold text-ink">Баланс норми</h3>
            <BalanceLine balance={data} />
            {data.days.length > 0 && (
                <div className="overflow-x-auto">
                    <table className="w-full border-collapse text-sm tabular-nums">
                        <thead>
                            <tr className="border-b border-line text-left text-ink-muted">
                                <th scope="col" className="py-2 pr-3 font-semibold">
                                    Дата
                                </th>
                                <th scope="col" className="px-2 py-2 font-semibold">
                                    Робота
                                </th>
                                <th scope="col" className="px-2 py-2 font-semibold">
                                    Зроблено / норма
                                </th>
                                <th scope="col" className="px-2 py-2 text-right font-semibold">
                                    %
                                </th>
                                <th scope="col" className="px-2 py-2 text-right font-semibold">
                                    Δ
                                </th>
                                <th scope="col" className="px-2 py-2 font-semibold">
                                    <span className="sr-only">Оплата</span>
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            {data.days.map((day) => (
                                <tr
                                    key={day.date}
                                    className={`border-b border-line ${day.paid ? 'text-ink-muted' : 'text-ink'}`}
                                >
                                    <th scope="row" className="py-2 pr-3 text-left font-normal">
                                        {formatFullDate(day.date)}
                                    </th>
                                    <td className="px-2 py-2">
                                        {day.tasks
                                            .map((task) => NORM_TASK_LABELS[task.task] ?? task.task)
                                            .join(', ')}
                                    </td>
                                    <td className="px-2 py-2">{doneText(day)}</td>
                                    <td className="px-2 py-2 text-right">{`${Math.round(day.percent)} %`}</td>
                                    <td
                                        className={`px-2 py-2 text-right ${day.paid ? '' : TONE_CLASS[balanceTone(day.delta_percent / 100)]}`}
                                    >
                                        {`${signed(day.delta_percent, 0)} %`}
                                    </td>
                                    <td className="px-2 py-2">{day.paid ? 'оплачено' : ''}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}

            <h3 className="m-0 mt-2 text-sm font-semibold text-ink">
                Норма за {CHART_DAYS} днів, до {formatFullDate(end)}
            </h3>
            {spec ? (
                <>
                    <LazyChart spec={spec} />
                    <BalanceLine balance={month.data} />
                    <ChartTable spec={spec} caption={spec.label} />
                </>
            ) : (
                <p className="m-0 text-sm text-ink-muted">
                    За останні {CHART_DAYS} днів жодного дня з нормою.
                </p>
            )}
        </section>
    );
}
