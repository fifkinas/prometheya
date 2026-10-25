import { useQuery } from '@tanstack/react-query';

import { productionApi, type UnitTimeline as Timeline } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Badge, Button, Skeleton } from '@/components/ui';
import { eventStageLabel, unitStageLabel } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';

import { kyivDayClock } from './kyivClock';
import { stepText } from './rackAge';

interface UnitTimelineProps {
    serial: string;
}

type TimelineEvent = Timeline['events'][number];
type TimelineRefusal = NonNullable<Timeline['refusals']>[number];
type TimelineRow =
    { kind: 'event'; event: TimelineEvent } | { kind: 'refusal'; refusal: TimelineRefusal };

/**
 * The steps and the pack's refused scans («КЯ-2») in one list by time. Both
 * come oldest first; a refusal at the same instant as a step stands after it.
 */
function byTime(events: TimelineEvent[], refusals: TimelineRefusal[]): TimelineRow[] {
    const at = (iso: string | null) => (iso ? Date.parse(iso) : Number.NEGATIVE_INFINITY);
    const rows: TimelineRow[] = events.map((event) => ({ kind: 'event', event }));
    for (const refusal of refusals) {
        const t = at(refusal.at);
        const later = rows.findIndex((row) => row.kind === 'event' && at(row.event.scanned_at) > t);
        const item: TimelineRow = { kind: 'refusal', refusal };
        if (later === -1) rows.push(item);
        else rows.splice(later, 0, item);
    }
    return rows;
}

/**
 * One pack's whole history, oldest first («Знайти виріб», «О-8», built with «П-2»).
 *
 * Every step says who, where, when, and how long it took since the one
 * before — the first counted from the print. The same component answers the
 * search card and a serial tapped in a rack list, so the two can never
 * disagree about a pack.
 */
export default function UnitTimeline({ serial }: UnitTimelineProps) {
    const timeline = useQuery({
        queryKey: productionKeys.unitTimeline(serial),
        queryFn: () => productionApi.getUnitTimeline(serial),
        retry: false,
    });

    if (timeline.isPending) return <Skeleton lines={4} />;
    if (timeline.isError) {
        return (
            <div role="alert" className="flex flex-col items-start gap-3 text-sm text-danger">
                {stationErrorText(timeline.error)}
                <Button size="sm" variant="secondary" onClick={() => void timeline.refetch()}>
                    Завантажити ще раз
                </Button>
            </div>
        );
    }
    return <TimelineBody data={timeline.data} />;
}

function TimelineBody({ data }: { data: Timeline }) {
    if (data.erased?.deleted_whole) {
        const e = data.erased;
        return (
            <p className="text-sm text-ink">
                Виріб <span className="tnum font-mono">{e.serial}</span> («{e.battery_name}»)
                видалено назавжди як тестовий {kyivDayClock(e.erased_at)} (
                {e.erased_by_name ?? 'невідомо'}). Надрукував {e.printed_by_name ?? 'невідомо'}{' '}
                {kyivDayClock(e.printed_at)}. Номер більше не діє — станція відхилить його скан.
            </p>
        );
    }
    if (data.erased) {
        const e = data.erased;
        return (
            <p className="text-sm text-ink">
                Етикетку <span className="tnum font-mono">{e.serial}</span> («{e.battery_name}»)
                стерто назавжди {kyivDayClock(e.erased_at)} ({e.erased_by_name ?? 'невідомо'}).
                Надрукував {e.printed_by_name ?? 'невідомо'} {kyivDayClock(e.printed_at)}, викинув{' '}
                {e.discarded_by_name ?? 'невідомо'} {kyivDayClock(e.discarded_at)}.
            </p>
        );
    }
    const unit = data.unit;
    if (!unit) return null;
    const rows = byTime(data.events, data.refusals ?? []);

    return (
        <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="tnum font-mono text-lg font-semibold text-ink">{unit.serial}</span>
                <span className="text-sm text-ink">{unit.battery_name}</span>
                <Badge tone={unit.current_stage === 'defect' ? 'danger' : 'neutral'} size="sm">
                    {unitStageLabel(unit.current_stage)}
                </Badge>
                {unit.rework_pass > 1 && (
                    <span className="text-sm text-ink-muted">прохід {unit.rework_pass}</span>
                )}
            </div>
            {unit.defect_reason || unit.defect_stage ? (
                <p className="text-sm text-danger">
                    Брак: {unit.defect_reason ?? 'причину не вказано'}
                    {unit.defect_stage ? `, етап: ${unit.defect_stage}` : ''}
                </p>
            ) : null}

            <ol className="flex flex-col divide-y divide-line rounded-md border border-line">
                <li className="flex flex-wrap items-baseline gap-x-3 px-3 py-2 text-sm">
                    <span className="tnum text-ink-muted">{kyivDayClock(unit.printed_at)}</span>
                    <span className="font-semibold text-ink">Надруковано</span>
                    <span className="text-ink-muted">{unit.printed_by_name ?? ''}</span>
                </li>
                {rows.map((row, i) => {
                    if (row.kind === 'refusal') {
                        const r = row.refusal;
                        return (
                            <li
                                key={`refusal:${r.id}`}
                                className="flex flex-wrap items-baseline gap-x-3 px-3 py-2 text-sm text-ink-muted"
                            >
                                <span className="tnum">{kyivDayClock(r.at)}</span>
                                <span>
                                    відмова · {r.detail} ·{' '}
                                    {r.workplace_label ?? r.workplace_code ?? '—'} ·{' '}
                                    {r.worker_name ?? 'стіл вільний'}
                                </span>
                            </li>
                        );
                    }
                    const event = row.event;
                    return (
                        <li
                            key={`${event.scanned_at ?? ''}:${i}`}
                            className="flex flex-wrap items-baseline gap-x-3 px-3 py-2 text-sm"
                        >
                            <span className="tnum text-ink-muted">
                                {kyivDayClock(event.scanned_at)}
                            </span>
                            <span
                                className={
                                    event.stage === 'tested_defect'
                                        ? 'font-semibold text-danger'
                                        : 'font-semibold text-ink'
                                }
                            >
                                {eventStageLabel(event.stage)}
                                {event.pass_no > 1 ? ` · прохід ${event.pass_no}` : ''}
                            </span>
                            <span className="text-ink">
                                {event.worker_name ?? 'стіл не закріплений'}
                            </span>
                            {event.workplace_code && (
                                <span className="font-mono text-ink-muted">
                                    {event.workplace_code}
                                </span>
                            )}
                            {event.source === 'found' && (
                                <span className="text-danger">
                                    {`знайшов(ла) на столі «${event.workplace_label ?? event.workplace_code ?? '—'}»`}
                                </span>
                            )}
                            {event.source === 'manual' && !event.workplace_code && (
                                <span className="text-ink-muted">з панелі</span>
                            )}
                            <span className="tnum ml-auto text-ink-muted">
                                {stepText(event.delta_seconds)}
                            </span>
                            {event.defect_reason && (
                                <span className="w-full text-danger">{event.defect_reason}</span>
                            )}
                        </li>
                    );
                })}
                {unit.discarded_at && (
                    <li className="flex flex-wrap items-baseline gap-x-3 px-3 py-2 text-sm">
                        <span className="tnum text-ink-muted">
                            {kyivDayClock(unit.discarded_at)}
                        </span>
                        <span className="font-semibold text-ink">Викинуто</span>
                        <span className="text-ink-muted">{unit.discarded_by_name ?? ''}</span>
                    </li>
                )}
            </ol>
            {data.events.length === 0 && !unit.discarded_at && (
                <p className="text-sm text-ink-muted">
                    Етикетку надруковано, але її ще ніде не сканували.
                </p>
            )}
        </div>
    );
}
