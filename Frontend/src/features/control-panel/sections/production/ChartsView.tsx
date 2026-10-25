import { lazy, Suspense, useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';

import { productionChartsApi, type ProductionCharts } from '@/api/productionCharts.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Input, Select, Skeleton } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { daysBeforeISO, formatFullDate, formatStartDate, todayKyivISO } from '@/lib/date';

import {
    defectsByProducerSpec,
    defectsByReasonSpec,
    normDates,
    normDaySpec,
    normLinesSpec,
    normOnDay,
    outputSpec,
    refusalsSpec,
    reworksSpec,
    tempoLines,
    tempoLabel,
    tempoSpec,
    topPeople,
    valueText,
    type ChartSpec,
} from './chartSeries';

const ProductionChart = lazy(() => import('./ProductionChart'));

/** The spans a director asks about; «Свій» opens two dates, held to 92 days by the server. */
const SPANS = [
    { days: 7, label: '7 днів' },
    { days: 30, label: '30 днів' },
    { days: 90, label: '90 днів' },
] as const;

/** The chart, in a box of its own height so the drawing arriving later moves nothing. */
export function LazyChart({ spec }: { spec: ChartSpec }) {
    return (
        <Suspense
            fallback={<div className="h-[260px] animate-pulse rounded-lg bg-surface-raised" />}
        >
            <ProductionChart spec={spec} />
        </Suspense>
    );
}

/** The same numbers as a table: the chart's colours are never the only way to read them. */
export function ChartTable({ spec, caption }: { spec: ChartSpec; caption?: string }) {
    return (
        <details className="mt-3 text-sm">
            <summary className="cursor-pointer text-ink-muted">Показати числа таблицею</summary>
            <div className="mt-2 max-h-[320px] overflow-auto">
                <table className="w-full border-collapse tabular-nums">
                    {caption && <caption className="sr-only">{caption}</caption>}
                    <thead>
                        <tr className="border-b border-line text-left text-ink-muted">
                            <th scope="col" className="py-1.5 pr-4 font-semibold">
                                {spec.horizontal ? '' : 'Дата'}
                            </th>
                            {spec.series.map((series) => (
                                <th
                                    key={series.key}
                                    scope="col"
                                    className="px-2 py-1.5 text-right font-semibold"
                                >
                                    {series.label}
                                </th>
                            ))}
                        </tr>
                    </thead>
                    <tbody>
                        {spec.rows.map((row) => (
                            <tr key={row.x} className="border-b border-line">
                                <th
                                    scope="row"
                                    className="py-1.5 pr-4 text-left font-normal text-ink"
                                >
                                    {row.x}
                                </th>
                                {spec.series.map((series) => {
                                    const value = row[series.key];
                                    return (
                                        <td
                                            key={series.key}
                                            className="px-2 py-1.5 text-right text-ink"
                                        >
                                            {typeof value === 'number'
                                                ? valueText(value, spec.unit)
                                                : '—'}
                                        </td>
                                    );
                                })}
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </details>
    );
}

function ChartCard({
    title,
    subtitle,
    children,
}: {
    title: string;
    subtitle?: string;
    children: ReactNode;
}) {
    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader title={title} subtitle={subtitle} />
            {children}
        </Card>
    );
}

/** Said in place of an empty axis: the chart has nothing to draw and says why. */
function Zero({ children }: { children: ReactNode }) {
    return <p className="m-0 text-sm text-ink-muted">{children}</p>;
}

function OneChart({ spec, zero }: { spec: ChartSpec | null; zero: string }) {
    if (!spec) return <Zero>{zero}</Zero>;
    return (
        <>
            <LazyChart spec={spec} />
            <ChartTable spec={spec} caption={spec.label} />
        </>
    );
}

/** (2) Norm % per person: the top eight as lines, then one chosen day for them as bars. */
function NormCard({ charts }: { charts: ProductionCharts }) {
    const dates = normDates(charts);
    const [picked, setPicked] = useState<string | null>(null);
    const day = picked && dates.includes(picked) ? picked : (dates[dates.length - 1] ?? null);
    const lines = normLinesSpec(charts);
    const top = new Set(topPeople(charts).map((person) => person.worker_id));
    const rest = day ? normOnDay(charts, day).filter((person) => !top.has(person.worker_id)) : [];
    const bars = day ? normDaySpec(charts, day) : null;

    return (
        <ChartCard
            title="Норма по людях"
            subtitle="Вісім людей з найбільшою кількістю сканів за період — лініями; день — стовпчиками."
        >
            {!lines || !day ? (
                <Zero>За цей період днів з нормою не було — сканів на столах з нормою немає.</Zero>
            ) : (
                <div className="flex flex-col gap-4">
                    <LazyChart spec={lines} />
                    <ChartTable spec={lines} caption={lines.label} />
                    <div className="w-48">
                        <Select
                            label="День"
                            selectSize="sm"
                            value={day}
                            onChange={(e) => setPicked(e.target.value)}
                            options={[...dates].reverse().map((date) => ({
                                value: date,
                                label: formatFullDate(date),
                            }))}
                        />
                    </div>
                    {bars ? (
                        <>
                            <LazyChart spec={bars} />
                            <ChartTable spec={bars} caption={bars.label} />
                        </>
                    ) : (
                        <Zero>
                            {`${formatFullDate(day)} ніхто з цих восьми не працював за нормою.`}
                        </Zero>
                    )}
                    {rest.length > 0 && (
                        <table className="w-full border-collapse text-sm tabular-nums">
                            <caption className="pb-1 text-left text-sm font-semibold text-ink">
                                {`Решта за ${formatStartDate(day)}`}
                            </caption>
                            <tbody>
                                {rest.map((person) => (
                                    <tr key={person.worker_id} className="border-b border-line">
                                        <th
                                            scope="row"
                                            className="py-1.5 pr-4 text-left font-normal text-ink"
                                        >
                                            {person.full_name}
                                            {person.post_label && (
                                                <span className="text-ink-muted">
                                                    {' '}
                                                    · {person.post_label}
                                                </span>
                                            )}
                                        </th>
                                        <td className="py-1.5 text-right text-ink">
                                            {valueText(person.percent, 'percent')}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    )}
                </div>
            )}
        </ChartCard>
    );
}

function TempoCard({ charts }: { charts: ProductionCharts }) {
    const spec = tempoSpec(charts);
    const { rest } = tempoLines(charts);
    return (
        <ChartCard
            title="Темп за виробами"
            subtitle="Медіана хвилин на виріб за тиждень, без перерв; тиждень з понеділка."
        >
            <OneChart
                spec={spec}
                zero="Темп ще не порахувати: за період немає трьох сканів поспіль за одним столом."
            />
            {spec && rest.length > 0 && (
                <p className="m-0 mt-2 text-sm text-ink-muted">
                    {`Не показано на графіку (мало сканів): ${rest.map(tempoLabel).join(', ')}.`}
                </p>
            )}
        </ChartCard>
    );
}

function Charts({ charts }: { charts: ProductionCharts }) {
    const refusals = charts.refusals_by_day;
    return (
        <div className="flex flex-col gap-6">
            <ChartCard title="Виготовлено по днях" subtitle="Скани за столами, за етапами.">
                <OneChart
                    spec={outputSpec(charts)}
                    zero="За цей період сканів зварювання й паяння не було — цех ще не сканував."
                />
            </ChartCard>

            <NormCard charts={charts} />

            <div className="grid min-w-0 gap-6 lg:grid-cols-2">
                <ChartCard title="Брак за причинами">
                    <OneChart spec={defectsByReasonSpec(charts)} zero="Браку не знайдено." />
                </ChartCard>
                <ChartCard title="Брак за тими, хто робив виріб">
                    <OneChart spec={defectsByProducerSpec(charts)} zero="Браку не знайдено." />
                </ChartCard>
            </div>

            <ChartCard
                title="Відмови сканера за 7 днів"
                subtitle={`${formatFullDate(refusals.start)} — ${formatFullDate(refusals.end)}: лічильник тримає лише останні сім днів, хоч який період вибрано.`}
            >
                {refusals.available ? (
                    <OneChart spec={refusalsSpec(charts)} zero="Відмов не було." />
                ) : (
                    <Zero>Відмови не прочитано: лічильник (Redis) не відповідає.</Zero>
                )}
            </ChartCard>

            <TempoCard charts={charts} />

            <ChartCard
                title="Повторні проходи по тижнях"
                subtitle="Вироби, що пройшли етап ще раз після повернення з ВТК."
            >
                <OneChart spec={reworksSpec(charts)} zero="Повторних проходів не було." />
            </ChartCard>
        </div>
    );
}

/**
 * «Виробництво → Графіки» («КЯ-6», 25.10.2026): six charts over one period,
 * every value from `GET /production/charts`. A chart with nothing to draw
 * says so in its own sentence instead of an empty axis.
 */
export default function ChartsView() {
    const today = todayKyivISO();
    const [span, setSpan] = useState<number | 'own'>(30);
    const [ownStart, setOwnStart] = useState(daysBeforeISO(today, 29));
    const [ownEnd, setOwnEnd] = useState(today);

    const start = span === 'own' ? ownStart : daysBeforeISO(today, span - 1);
    const end = span === 'own' ? ownEnd : today;
    const ready = start !== '' && end !== '';

    const charts = useQuery({
        queryKey: productionKeys.charts(start, end),
        queryFn: () => productionChartsApi.charts(start, end),
        enabled: ready,
        staleTime: 300_000,
    });

    return (
        <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-end gap-3">
                <div role="group" aria-label="Період" className="flex flex-wrap gap-2">
                    {SPANS.map((option) => (
                        <Button
                            key={option.days}
                            size="sm"
                            variant={span === option.days ? 'primary' : 'outline'}
                            aria-pressed={span === option.days}
                            onClick={() => setSpan(option.days)}
                        >
                            {option.label}
                        </Button>
                    ))}
                    <Button
                        size="sm"
                        variant={span === 'own' ? 'primary' : 'outline'}
                        aria-pressed={span === 'own'}
                        onClick={() => setSpan('own')}
                    >
                        Свій період
                    </Button>
                </div>
                {span === 'own' && (
                    <>
                        <div className="w-40">
                            <Input
                                label="Від"
                                type="date"
                                inputSize="sm"
                                value={ownStart}
                                max={today}
                                onChange={(e) => setOwnStart(e.target.value)}
                            />
                        </div>
                        <div className="w-40">
                            <Input
                                label="До"
                                type="date"
                                inputSize="sm"
                                value={ownEnd}
                                max={today}
                                onChange={(e) => setOwnEnd(e.target.value)}
                            />
                        </div>
                    </>
                )}
            </div>

            {!ready ? (
                <p className="m-0 text-sm text-ink-muted">Вкажіть обидві дати.</p>
            ) : charts.isPending ? (
                <Skeleton lines={8} />
            ) : charts.isError ? (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {stationErrorText(charts.error)}
                </p>
            ) : (
                <Charts charts={charts.data} />
            )}
        </div>
    );
}
