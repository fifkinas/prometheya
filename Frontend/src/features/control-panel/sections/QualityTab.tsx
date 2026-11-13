import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, CalendarRange } from 'lucide-react';

import { Button, Card, CardHeader, EmptyState, StatCard } from '@/components/ui';
import { directorApi } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { daysAgoLocalISO, todayLocalISO } from '@/lib/date';
import DefectReasonsPanel from '@/features/control-panel/sections/widgets/DefectReasonsPanel';
import QualityAlertsPanel, {
    QualityThresholdsPanel,
} from '@/features/control-panel/sections/widgets/QualityAlertsPanel';

/** Longer than this and the lists stop being a ranking and become a report. */
const TOP_ROWS = 10;

interface QualityTabProps {
    /** manage_system: whether the reason dictionary is editable here. */
    canManage: boolean;
    /** manage_production: whether the thresholds of the signals are editable here. */
    canManageProduction: boolean;
    /**
     * «Р-27d» 3d-3: «Показники» (the period's figures and the signals sent)
     * or «Налаштування» (the signal thresholds, then the reasons dictionary —
     * P-105b, R7). Absent — everything once, as before.
     */
    part?: 'figures' | 'settings' | undefined;
}

interface BreakdownRow {
    name: string;
    good: number;
    defect: number;
    defect_rate: number;
}

/**
 * One ranking — people, batteries, causes or stages — worst first.
 *
 * The bar is drawn against the biggest row in its own list, not against the
 * period total: with a total denominator every bar but the leader is a sliver,
 * which is precisely the comparison the director came here to make.
 */
function Breakdown({
    title,
    subtitle,
    rows,
    empty,
    unit = 'шт.',
}: {
    title: string;
    subtitle: string;
    rows: BreakdownRow[];
    empty: string;
    unit?: string;
}) {
    const top = rows.filter((row) => row.defect > 0).slice(0, TOP_ROWS);
    const peak = top.length > 0 ? Math.max(...top.map((row) => row.defect)) : 0;

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader title={title} subtitle={subtitle} />
            {top.length === 0 ? (
                <EmptyState title={empty} />
            ) : (
                <div className="flex flex-col gap-3">
                    {top.map((row) => (
                        <div key={row.name} className="flex min-w-0 flex-col gap-1">
                            <div className="flex min-w-0 items-baseline justify-between gap-3">
                                <span className="min-w-0 truncate text-sm font-semibold text-ink">
                                    {row.name}
                                </span>
                                <span className="tnum shrink-0 text-sm text-ink-muted">
                                    <span className="font-semibold text-danger">{row.defect}</span>{' '}
                                    {unit}
                                    {row.good > 0 && ` · ${row.defect_rate}%`}
                                </span>
                            </div>
                            <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-hover">
                                <div
                                    className="h-full rounded-full bg-danger"
                                    style={{
                                        width: `${peak > 0 ? (row.defect * 100) / peak : 0}%`,
                                    }}
                                />
                            </div>
                        </div>
                    ))}
                </div>
            )}
        </Card>
    );
}

/**
 * «Якість» — where the scrap goes.
 *
 * Until now a defect was a boolean on a work log: counted in the Friday
 * Telegram message, invisible everywhere else, and passed into the daily report
 * as good production. This tab is the whole picture — how much, whose, on what,
 * why, and at which stage it was caught — over any period the director picks.
 */
export default function QualityTab({ canManage, canManageProduction, part }: QualityTabProps) {
    const [from, setFrom] = useState(daysAgoLocalISO(6));
    const [to, setTo] = useState(todayLocalISO());

    const invalidRange = from > to;

    const { data, isLoading, isError } = useQuery({
        queryKey: directorKeys.quality(from, to),
        queryFn: () => directorApi.getQualityAnalytics(from, to),
        // The server refuses an inverted range with a 422; there is no reason
        // to make it say so while the director is still typing the second date.
        enabled: !invalidRange && part !== 'settings',
    });

    // The share that colours the period is the stored threshold of the
    // signals («АВ-1»), the same number the foremen are told by; until it has
    // arrived nothing is coloured. One request with the panel below.
    const signals = useQuery({
        queryKey: directorKeys.qualityAlerts(from, to),
        queryFn: () => directorApi.getQualityAlerts(from, to),
        enabled: !invalidRange && part !== 'settings',
    });
    const highRate = signals.data?.settings.defect_alert_percent;

    const setPeriod = (days: number) => {
        setFrom(daysAgoLocalISO(days - 1));
        setTo(todayLocalISO());
    };

    if (part === 'settings') {
        return (
            <div className="flex flex-col gap-8">
                <QualityThresholdsPanel canEdit={canManageProduction} />
                <DefectReasonsPanel canManage={canManage} />
            </div>
        );
    }

    const totals = data?.totals;
    const built = (totals?.good ?? 0) + (totals?.defect ?? 0);

    return (
        <div className="flex flex-col gap-8">
            <Card padding="md">
                <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
                    <div className="flex flex-col gap-2">
                        <span className="flex items-center gap-2 text-sm font-semibold text-ink">
                            <CalendarRange size={16} aria-hidden="true" />
                            Період
                        </span>
                        <div className="flex flex-wrap items-center gap-2">
                            <input
                                type="date"
                                aria-label="Початок періоду"
                                value={from}
                                max={to}
                                onChange={(e) => setFrom(e.target.value)}
                                className="min-w-0 rounded-lg border border-line-strong bg-surface-raised/50 px-4 py-3 text-sm font-semibold text-ink shadow-sm outline-none transition-colors focus:border-accent"
                            />
                            <span className="text-ink-muted">—</span>
                            <input
                                type="date"
                                aria-label="Кінець періоду"
                                value={to}
                                min={from}
                                onChange={(e) => setTo(e.target.value)}
                                className="min-w-0 rounded-lg border border-line-strong bg-surface-raised/50 px-4 py-3 text-sm font-semibold text-ink shadow-sm outline-none transition-colors focus:border-accent"
                            />
                        </div>
                    </div>
                    <div className="flex flex-wrap gap-2">
                        <Button size="sm" variant="secondary" onClick={() => setPeriod(1)}>
                            Сьогодні
                        </Button>
                        <Button size="sm" variant="secondary" onClick={() => setPeriod(7)}>
                            7 днів
                        </Button>
                        <Button size="sm" variant="secondary" onClick={() => setPeriod(30)}>
                            30 днів
                        </Button>
                    </div>
                </div>
            </Card>

            {invalidRange ? (
                <Card padding="lg">
                    <EmptyState
                        icon={<AlertTriangle size={20} aria-hidden="true" />}
                        title="Початок періоду пізніше за кінець"
                        description="Оберіть дати у правильному порядку."
                    />
                </Card>
            ) : isError ? (
                <Card padding="lg">
                    <EmptyState
                        icon={<AlertTriangle size={20} aria-hidden="true" />}
                        title="Не вдалося завантажити дані про якість"
                        description="Спробуйте оновити сторінку."
                    />
                </Card>
            ) : isLoading || !data ? (
                <Card padding="lg">
                    <div className="py-6 text-center text-sm font-semibold text-ink-subtle">
                        Завантаження…
                    </div>
                </Card>
            ) : (
                <>
                    <section className="grid grid-cols-2 gap-3 lg:grid-cols-4 lg:gap-4">
                        <StatCard label="Придатних" value={data.totals.good} hint="шт." />
                        <StatCard
                            label="Брак"
                            value={data.totals.defect}
                            hint="шт."
                            tone={data.totals.defect > 0 ? 'danger' : 'default'}
                        />
                        <StatCard
                            label="% браку"
                            // A string, so the card renders «7.5%» as written
                            // instead of animating a count-up to 7.
                            value={`${data.totals.defect_rate}%`}
                            tone={
                                highRate !== undefined && data.totals.defect_rate >= highRate
                                    ? 'danger'
                                    : 'default'
                            }
                            hint={
                                highRate === undefined
                                    ? 'від усього виготовленого'
                                    : `від усього виготовленого, поріг сигналу ${highRate}%`
                            }
                        />
                        <StatCard label="Виготовлено разом" value={built} hint="шт. із браком" />
                    </section>

                    <div className="grid grid-cols-1 gap-8 xl:grid-cols-2">
                        <Breakdown
                            title="Причини браку"
                            subtitle="Що саме ламається. «Не вказано» — брак, зафіксований без причини: кількість обов’язкова, причина ні."
                            rows={data.by_reason.map((row) => ({ ...row, name: row.reason }))}
                            empty="Причин не зафіксовано"
                        />
                        <Breakdown
                            title="Де виявляють"
                            subtitle="Етап, на якому брак спіймали. Чим пізніше — тим дорожче він обійшовся."
                            rows={data.by_stage.map((row) => ({ ...row, name: row.stage }))}
                            empty="Етапів не зафіксовано"
                        />
                        <Breakdown
                            title="Люди"
                            subtitle="Найбільше браку за період. Поруч — частка від того, що людина виготовила."
                            rows={data.by_worker.map((row) => ({ ...row, name: row.full_name }))}
                            empty="Браку за працівниками немає"
                        />
                        <Breakdown
                            title="Батареї"
                            subtitle="Моделі, на яких брак трапляється найчастіше."
                            rows={data.by_battery.map((row) => ({
                                ...row,
                                name: row.battery_name,
                            }))}
                            empty="Браку за батареями немає"
                        />
                    </div>
                </>
            )}

            {!invalidRange && (
                // The legacy all-in-one render draws the editor below, which
                // states the rule itself — so the list does not repeat it.
                <QualityAlertsPanel from={from} to={to} showRule={part !== undefined} />
            )}

            {part === undefined && (
                <>
                    <QualityThresholdsPanel canEdit={canManageProduction} />
                    <DefectReasonsPanel canManage={canManage} />
                </>
            )}
        </div>
    );
}
