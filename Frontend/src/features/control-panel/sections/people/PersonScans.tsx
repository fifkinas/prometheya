import { useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { productionApi, type ScanEvent } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Skeleton, StatCard } from '@/components/ui';
import ChangeArticleModal, {
    type ChangeArticleItem,
} from '@/features/control-panel/sections/production/ChangeArticleModal';
import NormBar from '@/features/control-panel/sections/production/NormBar';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import {
    EVENT_STAGE_LABELS,
    eventStageLabel,
    STATION_KIND_LABELS,
} from '@/features/production/stageLabels';
import { stepText } from '@/features/control-panel/sections/production/rackAge';
import { perPack, spanText, TEMPO_FAMILY_LABELS } from '@/features/production/tempo';
import { stationErrorText } from '@/features/stations/stationErrors';
import { formatFullDate } from '@/lib/date';
import { serialForPeople } from '@/lib/serial';

/**
 * «7 шт за 35 хв · 5,0 хв/шт» on a pile's first scan («КЯ-11»); after a
 * break the pile is untimed, so only its size is said.
 */
function batchText(event: ScanEvent): string {
    const size = event.batch_size ?? 1;
    if (event.interval_seconds == null || event.is_break) return `пачка ${size} шт`;
    return `${size} шт за ${spanText(event.interval_seconds * size)} · ${perPack(event.interval_seconds)}`;
}

const COUNTED = ['assembled', 'welded', 'soldered', 'tested_ok', 'tested_defect'] as const;

/** How long a press must last to start choosing several packs («КЯ-14»). */
export const LONG_PRESS_MS = 500;

/**
 * The packs behind the chosen serials, one item each: the list is newest
 * first, so a pack scanned twice is described by its latest step.
 */
function chosenItems(events: ScanEvent[], chosen: Set<string>): ChangeArticleItem[] {
    const items = new Map<string, ChangeArticleItem>();
    for (const event of events) {
        if (!chosen.has(event.serial) || items.has(event.serial)) continue;
        items.set(event.serial, {
            serial: event.serial,
            battery_name: event.battery_name,
            stage: eventStageLabel(event.stage),
            maker: event.worker_name,
            at: event.scanned_at,
        });
    }
    return [...items.values()];
}

interface PersonScansProps {
    workerId: number;
    /** The day the panel is showing. */
    attDate: string;
    /** CORRECT_PRODUCTION: the rows become choosable for «Змінити виріб» («КЯ-14»). */
    canCorrect?: boolean;
}

/**
 * One person's scans on the chosen day, and their norm («З-8»).
 *
 * The tab beside «Виробіток», and a different book: that one is what the
 * foreman wrote, this one is what the stations recorded. Every event is
 * listed — reprints and desk-marked defects included, since it is their
 * history — while the five counts leave `manual` events out, so they agree
 * with the person's row on the production board. «Зібрано» is one of them
 * since «П-1» (20.09.2026): the assembly bench scans, so whoever fills the
 * holders finally has a figure on this tab too.
 *
 * The norm comes from the scans when there are any and from the foreman's
 * book when there are none; the tab says which, because «98 %» means
 * something different in each. No money here: the piece bonus belongs to
 * «Оплати», behind export_salary, and this tab is behind view_production.
 *
 * With CORRECT_PRODUCTION the rows are choosable («КЯ-14»): a tap chooses
 * one pack, a press held for half a second — or «Вибрати кілька» — turns
 * on a column of boxes for several, and the bar over the list opens
 * «Змінити виріб». A row chooses its pack, so the same pack scanned at two
 * stages is one choice. The server decides who may be changed; a person's
 * own packs are refused there in words.
 */
export default function PersonScans({ workerId, attDate, canCorrect = false }: PersonScansProps) {
    const [chosen, setChosen] = useState<Set<string>>(() => new Set());
    const [several, setSeveral] = useState(false);
    const [changing, setChanging] = useState(false);
    const pressTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
    const pressFired = useRef(false);
    const scans = useQuery({
        queryKey: productionKeys.workerScans(workerId, attDate),
        queryFn: () => productionApi.getWorkerScans(workerId, attDate),
    });
    const norms = useQuery({
        queryKey: productionKeys.norms(workerId, attDate),
        queryFn: () => productionApi.getNorms(workerId, attDate),
    });

    if (scans.isPending) return <Skeleton lines={4} />;
    if (scans.isError) {
        return (
            <p role="alert" className="text-sm text-danger">
                {stationErrorText(scans.error)}
            </p>
        );
    }

    const { events, counts, tempo, batch_sizes: batchSizes = [] } = scans.data;
    const tasks = norms.data?.tasks ?? [];

    const toggle = (serial: string) =>
        setChosen((was) => {
            const next = new Set(was);
            if (next.has(serial)) next.delete(serial);
            else next.add(serial);
            return next;
        });
    const tap = (serial: string) => {
        // The click that ends a long press is not a second choice.
        if (pressFired.current) {
            pressFired.current = false;
            return;
        }
        if (several) toggle(serial);
        else
            setChosen((was) => (was.size === 1 && was.has(serial) ? new Set() : new Set([serial])));
    };
    const cancelPress = () => {
        if (pressTimer.current !== null) clearTimeout(pressTimer.current);
        pressTimer.current = null;
    };
    const startPress = (serial: string) => {
        cancelPress();
        pressFired.current = false;
        pressTimer.current = setTimeout(() => {
            pressTimer.current = null;
            pressFired.current = true;
            setSeveral(true);
            setChosen((was) => new Set(was).add(serial));
        }, LONG_PRESS_MS);
    };
    const clearChoice = () => {
        setChosen(new Set());
        setSeveral(false);
    };
    const rowProps = (serial: string) =>
        canCorrect
            ? {
                  role: 'button' as const,
                  tabIndex: 0,
                  'aria-pressed': chosen.has(serial),
                  onClick: () => tap(serial),
                  onKeyDown: (e: React.KeyboardEvent) => {
                      if (e.key !== 'Enter' && e.key !== ' ') return;
                      e.preventDefault();
                      tap(serial);
                  },
                  onPointerDown: () => startPress(serial),
                  onPointerUp: cancelPress,
                  onPointerLeave: cancelPress,
                  onPointerCancel: cancelPress,
                  // A held finger opens the browser's menu otherwise.
                  onContextMenu: (e: React.MouseEvent) => e.preventDefault(),
              }
            : {};

    return (
        <div className="flex flex-col gap-4">
            {events.length === 0 ? (
                <p className="text-sm text-ink-muted">
                    За {formatFullDate(attDate)} сканувань немає: людина не була закріплена за
                    столом або станції цього дня не працювали.
                </p>
            ) : (
                <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-5">
                    {COUNTED.map((stage) => (
                        <StatCard
                            key={stage}
                            label={EVENT_STAGE_LABELS[stage]}
                            value={counts[stage]}
                        />
                    ))}
                </div>
            )}

            {/* «П-6»: the day's tempo in one line, the breaks it cut beside it. */}
            {tempo && (
                <p className="text-sm text-ink">
                    {[
                        `Темп (${TEMPO_FAMILY_LABELS[tempo.stage].toLowerCase()}): ${perPack(tempo.median_seconds)}, медіана з ${tempo.n}`,
                        tempo.breaks > 0 &&
                            `перерв: ${tempo.breaks}, разом ${spanText(tempo.break_seconds)}`,
                        // «КЯ-11»: the habit is visible — a pile is timed per pack.
                        batchSizes.length > 0 && `пачками по ${batchSizes.join(', ')}`,
                    ]
                        .filter(Boolean)
                        .join(' · ')}
                </p>
            )}

            {norms.isError ? (
                <p role="alert" className="text-sm text-danger">
                    {stationErrorText(norms.error)}
                </p>
            ) : (
                tasks.length > 0 && (
                    <div className="flex flex-col gap-3 rounded-lg border border-line p-4">
                        {norms.data?.source === 'foreman' && (
                            <p className="text-xs text-ink-muted">
                                Норму пораховано за табелем бригадира: сканувань цього дня немає.
                            </p>
                        )}
                        {tasks.map((task) => (
                            <div key={task.task} className="flex flex-col gap-1">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                    <span className="text-sm font-semibold text-ink">
                                        {STATION_KIND_LABELS[task.task]}
                                    </span>
                                    <NormBar
                                        percent={task.percent}
                                        withoutNorm={task.without_norm}
                                    />
                                </div>
                                <ul className="text-xs text-ink-muted">
                                    {task.articles.map((article) => (
                                        // The foreman fallback may send a negative id
                                        // for an article with no card; the name joins it.
                                        <li
                                            key={`${article.battery_id}:${article.battery_name}`}
                                            className="tnum"
                                        >
                                            {article.battery_name}: {article.count} шт.
                                            {article.norm === null
                                                ? ', норму не задано'
                                                : ` з ${article.norm}`}
                                        </li>
                                    ))}
                                </ul>
                            </div>
                        ))}
                    </div>
                )
            )}

            {events.length > 0 && canCorrect && (
                <div className="flex flex-wrap items-center gap-3">
                    {chosen.size > 0 ? (
                        <>
                            <span className="tnum text-sm font-semibold text-ink">
                                Обрано {chosen.size}
                            </span>
                            <Button size="sm" onClick={() => setChanging(true)}>
                                Змінити виріб…
                            </Button>
                            <Button size="sm" variant="ghost" onClick={clearChoice}>
                                Зняти вибір
                            </Button>
                        </>
                    ) : (
                        <span className="text-sm text-ink-muted">
                            Торкніться рядка, щоб змінити виріб пакета; утримайте, щоб обрати
                            кілька.
                        </span>
                    )}
                    {!several && (
                        <Button size="sm" variant="ghost" onClick={() => setSeveral(true)}>
                            Вибрати кілька
                        </Button>
                    )}
                </div>
            )}

            {events.length > 0 && (
                <ol className="max-h-[420px] overflow-y-auto rounded-md border border-line">
                    {events.map((event) => [
                        <li
                            key={event.id}
                            {...rowProps(event.serial)}
                            className={`flex items-baseline gap-3 border-t border-line px-3 py-2 text-sm first:border-t-0 ${
                                canCorrect
                                    ? 'cursor-pointer select-none hover:bg-surface-hover'
                                    : ''
                            } ${chosen.has(event.serial) ? 'bg-surface-hover' : ''}`}
                        >
                            {canCorrect && several && (
                                <input
                                    type="checkbox"
                                    aria-label={`Обрати ${serialForPeople(event.serial)}`}
                                    checked={chosen.has(event.serial)}
                                    // The row's tap toggles it; the box only shows it.
                                    readOnly
                                    tabIndex={-1}
                                    className="shrink-0 self-center"
                                />
                            )}
                            <span className="tnum w-12 shrink-0 text-ink-muted">
                                {kyivClock(event.scanned_at)}
                            </span>
                            {/* The time this pack took after the previous scan of
                                the run; a break gets its own row below instead. */}
                            <span className="tnum w-16 shrink-0 text-xs text-ink-subtle">
                                {event.interval_seconds != null && !event.is_break
                                    ? stepText(Math.round(event.interval_seconds))
                                    : ''}
                            </span>
                            <span className="min-w-0 flex-1">
                                <span className="font-semibold text-ink">
                                    {eventStageLabel(event.stage)}
                                </span>{' '}
                                <span className="text-ink-muted">{event.battery_name}</span>
                                {event.pass_no > 1 && (
                                    <span className="text-xs text-warning">
                                        {' '}
                                        прохід {event.pass_no}
                                    </span>
                                )}
                                {event.source === 'manual' && (
                                    <span className="text-xs text-ink-subtle"> вручну</span>
                                )}
                                {(event.batch_size ?? 1) > 1 && (
                                    <span className="text-xs text-ink-subtle">
                                        {' '}
                                        {batchText(event)}
                                    </span>
                                )}
                                {/* «КЯ-1»: listed, and counted for nobody. */}
                                {event.source === 'found' && (
                                    <span className="text-xs text-ink-subtle">
                                        {' '}
                                        знайдений брак, не зараховується
                                    </span>
                                )}
                            </span>
                            {event.workplace_code && (
                                <span className="shrink-0 font-mono text-xs text-ink-subtle">
                                    {event.workplace_code}
                                </span>
                            )}
                            <span className="shrink-0 font-mono text-xs text-ink-muted">
                                {serialForPeople(event.serial)}
                            </span>
                        </li>,
                        // Newest first: the gap lies between this scan and the
                        // older one under it, so the break row sits below.
                        event.is_break && event.interval_seconds != null && (
                            <li
                                key={`${event.id}-break`}
                                className="border-t border-line bg-surface-hover px-3 py-1.5 text-xs text-ink-muted"
                            >
                                {`перерва ${spanText(event.interval_seconds * (event.batch_size ?? 1))}`}
                            </li>
                        ),
                    ])}
                </ol>
            )}

            {changing && (
                <ChangeArticleModal
                    items={chosenItems(events, chosen)}
                    onClose={() => setChanging(false)}
                    onChanged={clearChoice}
                />
            )}
        </div>
    );
}
