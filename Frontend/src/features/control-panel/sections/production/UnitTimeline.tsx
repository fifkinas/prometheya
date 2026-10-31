import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Pencil, RotateCcw, ShieldAlert, Trash2, UserRoundPen, UsersRound } from 'lucide-react';

import {
    productionApi,
    type ArticleChange,
    type TimelineEvent,
    type UnattributedRun,
    type UnitTimeline as Timeline,
} from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Badge, Button, Skeleton } from '@/components/ui';
import { eventStageLabel, unitStageLabel } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';

import { serialForPeople } from '@/lib/serial';
import ChangeArticleModal from './ChangeArticleModal';
import { kyivDayClock, kyivISODate } from './kyivClock';
import MarkDefectModal from './MarkDefectModal';
import { stepText } from './rackAge';
import RecreditModal from './RecreditModal';
import RecreditRunModal, { type RunTable } from './RecreditRunModal';
import { useDefectExit } from './useDefectExit';

interface UnitTimelineProps {
    serial: string;
    /**
     * correct_production («КЯ-4»): the four corrections are drawn —
     * «Позначити брак», «На переробку», «Списати» on the pack,
     * «Зарахувати іншому» on each work scan, and «Змінити виріб…» for the
     * pack («КЯ-14»). Off by default: a rack list opens the same timeline to
     * read it.
     */
    canCorrect?: boolean;
}

/** The scans that are somebody's work; a reprint is a label, credited to nobody. */
const WORK_STAGES = new Set(['assembled', 'welded', 'soldered', 'tested_ok', 'tested_defect']);

/** Where a pack may still be marked defective by hand: it was scanned and is not off the floor. */
const MARKABLE = new Set(['assembled', 'welded', 'soldered', 'ready']);

type TimelineRefusal = NonNullable<Timeline['refusals']>[number];
type TimelineRow =
    | { kind: 'event'; event: TimelineEvent }
    | { kind: 'refusal'; refusal: TimelineRefusal }
    | { kind: 'article'; change: ArticleChange };

/**
 * The steps, the pack's refused scans («КЯ-2») and its article changes
 * («КЯ-14») in one list by time. All come oldest first; a refusal or a
 * change at the same instant as a step stands after it.
 */
function byTime(
    events: TimelineEvent[],
    refusals: TimelineRefusal[],
    changes: ArticleChange[] = [],
): TimelineRow[] {
    const at = (iso: string | null) => (iso ? Date.parse(iso) : Number.NEGATIVE_INFINITY);
    const rows: TimelineRow[] = events.map((event) => ({ kind: 'event', event }));
    const place = (t: number, item: TimelineRow) => {
        const later = rows.findIndex((row) => row.kind === 'event' && at(row.event.scanned_at) > t);
        if (later === -1) rows.push(item);
        else rows.splice(later, 0, item);
    };
    for (const refusal of refusals) place(at(refusal.at), { kind: 'refusal', refusal });
    for (const change of changes) place(at(change.corrected_at), { kind: 'article', change });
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
export default function UnitTimeline({ serial, canCorrect = false }: UnitTimelineProps) {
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
    return <TimelineBody data={timeline.data} canCorrect={canCorrect} />;
}

/**
 * The pack's own corrections («КЯ-4»): a defect marked by hand, and the two
 * ways off the shelf once it is there. Mounted only for a holder of the right,
 * so the confirm and the toast it needs are never asked of a reading screen.
 *
 * «Змінити виріб…» («КЯ-14») opens the same dialog as a person's scans for
 * this one pack; a binned label has nothing left to change.
 */
function UnitActions({
    unit,
    lastStep,
}: {
    unit: NonNullable<Timeline['unit']>;
    lastStep: TimelineEvent | undefined;
}) {
    const [marking, setMarking] = useState(false);
    const [changing, setChanging] = useState(false);
    const { rework, scrap, busy } = useDefectExit();

    const changeable = unit.discarded_at === null;
    if (!MARKABLE.has(unit.current_stage) && unit.current_stage !== 'defect' && !changeable) {
        return null;
    }
    return (
        <div className="flex flex-wrap gap-2">
            {changeable && (
                <Button size="sm" variant="secondary" onClick={() => setChanging(true)}>
                    <Pencil size={14} aria-hidden="true" />
                    Змінити виріб…
                </Button>
            )}
            {MARKABLE.has(unit.current_stage) && (
                <Button size="sm" variant="secondary" onClick={() => setMarking(true)}>
                    <ShieldAlert size={14} aria-hidden="true" />
                    Позначити брак
                </Button>
            )}
            {unit.current_stage === 'defect' && (
                <>
                    <Button
                        size="sm"
                        variant="secondary"
                        disabled={busy !== undefined}
                        isLoading={busy?.to === 'rework'}
                        onClick={() => rework(unit.serial)}
                    >
                        <RotateCcw size={14} aria-hidden="true" />
                        На переробку
                    </Button>
                    <Button
                        size="sm"
                        variant="danger"
                        disabled={busy !== undefined}
                        isLoading={busy?.to === 'scrap'}
                        onClick={() => void scrap(unit)}
                    >
                        <Trash2 size={14} aria-hidden="true" />
                        Списати
                    </Button>
                </>
            )}
            {marking && (
                <MarkDefectModal
                    serial={unit.serial}
                    batteryName={unit.battery_name}
                    onClose={() => setMarking(false)}
                />
            )}
            {changing && (
                <ChangeArticleModal
                    items={[
                        {
                            serial: unit.serial,
                            battery_name: unit.battery_name,
                            stage: unitStageLabel(unit.current_stage),
                            maker: lastStep?.worker_name ?? null,
                            at: lastStep?.scanned_at ?? unit.printed_at,
                        },
                    ]}
                    onClose={() => setChanging(false)}
                />
            )}
        </div>
    );
}

/** «з Іваненка на Петренка, 26.09 10:15, Бойко: причина» — one hand correction of a scan. */
function CorrectionLines({ event }: { event: TimelineEvent }) {
    if (!event.corrections?.length) return null;
    return (
        <ul className="w-full text-xs text-ink-muted">
            {event.corrections.map((c, i) => (
                <li key={`${c.corrected_at ?? ''}:${i}`}>
                    {`Зараховано іншому ${kyivDayClock(c.corrected_at)}: з ${c.from_worker_name ?? 'нікого'} на ${c.to_worker_name} (${c.corrected_by_name}) — ${c.reason}`}
                </li>
            ))}
        </ul>
    );
}

/**
 * A scan nobody was bound for, at a table («КЯ-13»): no id and no name. A
 * masked person («приховано», «інша дільниця») has a name and is somebody's;
 * a defect put aside at a work table is not work the board counts.
 */
function isNobodys(event: TimelineEvent): boolean {
    return (
        event.worker_id == null &&
        event.worker_name === null &&
        Boolean(event.workplace_code) &&
        event.source !== 'found'
    );
}

const NO_LONGER_NOBODYS = 'Цей скан уже не нічий — оновіть сторінку виробу.';

/** A scan the server sent with its id; the button is drawn only for one. */
function withId(event: TimelineEvent): TimelineEvent & { id: number } {
    if (event.id === undefined) throw new Error('a scan without an id cannot be corrected');
    return { ...event, id: event.id };
}

function TimelineBody({ data, canCorrect }: { data: Timeline; canCorrect: boolean }) {
    const [recrediting, setRecrediting] = useState<(TimelineEvent & { id: number }) | null>(null);
    const queryClient = useQueryClient();
    const [runOf, setRunOf] = useState<{ table: RunTable; run: UnattributedRun } | null>(null);
    const [runRefusal, setRunRefusal] = useState<{ eventId: number; text: string } | null>(null);

    // «КЯ-13»: the run a nobody's scan belongs to is the day's «Нічиї скани»
    // read, the one the board's panel draws — so both open the same run.
    const openRun = async (eventId: number, scannedAt: string) => {
        setRunRefusal(null);
        const day = kyivISODate(scannedAt);
        try {
            const runs = await queryClient.fetchQuery({
                queryKey: productionKeys.unattributed(day),
                queryFn: () => productionApi.getUnattributed(day),
            });
            for (const table of runs.tables) {
                const run = table.runs.find((r) => r.event_ids.includes(eventId));
                if (run) {
                    setRunOf({ table, run });
                    return;
                }
            }
            setRunRefusal({ eventId, text: NO_LONGER_NOBODYS });
        } catch (error) {
            setRunRefusal({ eventId, text: stationErrorText(error) });
        }
    };

    if (data.erased?.deleted_whole) {
        const e = data.erased;
        return (
            <p className="text-sm text-ink">
                Виріб <span className="tnum font-mono">{serialForPeople(e.serial)}</span> («
                {e.battery_name}») видалено назавжди як тестовий {kyivDayClock(e.erased_at)} (
                {e.erased_by_name ?? 'невідомо'}). Надрукував {e.printed_by_name ?? 'невідомо'}{' '}
                {kyivDayClock(e.printed_at)}. Номер більше не діє — станція відхилить його скан.
            </p>
        );
    }
    if (data.erased) {
        const e = data.erased;
        return (
            <p className="text-sm text-ink">
                Етикетку <span className="tnum font-mono">{serialForPeople(e.serial)}</span> («
                {e.battery_name}») стерто назавжди {kyivDayClock(e.erased_at)} (
                {e.erased_by_name ?? 'невідомо'}). Надрукував {e.printed_by_name ?? 'невідомо'}{' '}
                {kyivDayClock(e.printed_at)}, викинув {e.discarded_by_name ?? 'невідомо'}{' '}
                {kyivDayClock(e.discarded_at)}.
            </p>
        );
    }
    const unit = data.unit;
    if (!unit) return null;
    const rows = byTime(data.events, data.refusals ?? [], data.article_changes ?? []);
    const lastStep = data.events.findLast((event) => WORK_STAGES.has(event.stage));

    return (
        <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="tnum font-mono text-lg font-semibold text-ink">
                    {serialForPeople(unit.serial)}
                </span>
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
            {canCorrect && <UnitActions unit={unit} lastStep={lastStep} />}

            <ol className="flex flex-col divide-y divide-line rounded-md border border-line">
                <li className="flex flex-wrap items-baseline gap-x-3 px-3 py-2 text-sm">
                    <span className="tnum text-ink-muted">{kyivDayClock(unit.printed_at)}</span>
                    <span className="font-semibold text-ink">Надруковано</span>
                    <span className="text-ink-muted">{unit.printed_by_name ?? ''}</span>
                </li>
                {rows.map((row, i) => {
                    if (row.kind === 'article') {
                        const c = row.change;
                        return (
                            <li
                                key={`article:${c.corrected_at ?? ''}:${i}`}
                                className="flex flex-wrap items-baseline gap-x-3 px-3 py-2 text-sm"
                            >
                                <span className="tnum text-ink-muted">
                                    {kyivDayClock(c.corrected_at)}
                                </span>
                                <span className="font-semibold text-ink">
                                    Виріб змінено: {c.from_battery_name} → {c.to_battery_name}
                                </span>
                                <span className="text-ink-muted">
                                    {c.corrected_by_name}, причина: {c.reason}
                                </span>
                            </li>
                        );
                    }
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
                            <CorrectionLines event={event} />
                            {canCorrect &&
                                event.id !== undefined &&
                                WORK_STAGES.has(event.stage) && (
                                    <Button
                                        size="sm"
                                        variant="ghost"
                                        className="-ml-2"
                                        onClick={() => setRecrediting(withId(event))}
                                    >
                                        <UserRoundPen size={14} aria-hidden="true" />
                                        Зарахувати іншому
                                    </Button>
                                )}
                            {canCorrect &&
                                event.id !== undefined &&
                                event.scanned_at &&
                                WORK_STAGES.has(event.stage) &&
                                isNobodys(event) && (
                                    <Button
                                        size="sm"
                                        variant="ghost"
                                        className="-ml-2"
                                        onClick={() => {
                                            const { id, scanned_at } = event;
                                            if (id !== undefined && scanned_at) {
                                                void openRun(id, scanned_at);
                                            }
                                        }}
                                    >
                                        <UsersRound size={14} aria-hidden="true" />
                                        Зарахувати разом із сусідніми…
                                    </Button>
                                )}
                            {runRefusal && runRefusal.eventId === event.id && (
                                <span role="alert" className="w-full text-danger">
                                    {runRefusal.text}
                                </span>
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
            {runOf && (
                <RecreditRunModal
                    table={runOf.table}
                    run={runOf.run}
                    onClose={() => setRunOf(null)}
                />
            )}
            {recrediting && (
                <RecreditModal
                    serial={unit.serial}
                    event={recrediting}
                    onClose={() => setRecrediting(null)}
                />
            )}
        </div>
    );
}
