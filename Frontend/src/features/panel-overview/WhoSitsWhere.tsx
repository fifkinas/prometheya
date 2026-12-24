import { useMemo, useRef, useState, type CSSProperties } from 'react';
import { useQuery } from '@tanstack/react-query';

import type { StaffMember } from '@/api/admin.api';
import { directorApi } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Badge, Skeleton } from '@/components/ui';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import HallCanvas, { type HallTable } from '@/features/hall/HallCanvas';
import { bounds, fitView, tintVar, type HallView } from '@/features/hall/hallCodes';

import { listOf } from './listOf';
import { count } from './overviewWords';
import { CardLink, CardNote, RetryButton } from './parts';
import {
    entranceOf,
    initialsOf,
    seatEvents,
    seatName,
    type Entrance,
    type ExpectedPerson,
    type HallSeat,
    type HallZone,
} from './overviewMath';
import { useBoxSize, useFitHeight, useRowsThatFit } from './useFitHeight';
import { useHallLive } from './useHallLive';

export interface WhoSitsWhereProps {
    workers: readonly StaffMember[];
    /** view_production: the drawing and the tables. Without it the tab says so. */
    canViewProduction: boolean;
    /** The viewer's rank: the day's plan and the door open at 5. */
    rank: number;
    /** view_action_logs: «Останні події» is a slice of the journal. */
    canViewActionLogs: boolean;
    /** A seat or a name opens the person; absent, they are plain text. */
    onPersonClick?: ((workerId: number) => void) | undefined;
    /** «Журнал» → the journal section; absent, the link is not drawn. */
    onOpenJournal?: (() => void) | undefined;
}

/** The plan is never a sliver: below this it takes its room and the page scrolls. */
const PLAN_MIN = 200;

// ------------------------------------------------------------------ a seat

const FACE =
    'relative grid size-[30px] shrink-0 place-items-center rounded-full font-bold [@media(min-width:1440px)]:size-[34px]';

function SeatFace({ seat, color }: { seat: HallSeat; color: HallZone['color'] }) {
    if (seat.state === 'seated' && seat.worker) {
        return (
            <span className={`${FACE} text-[11px] text-on-zone`}>
                <span
                    aria-hidden="true"
                    className="absolute inset-0 rounded-full"
                    style={{ background: tintVar(color) }}
                />
                <span className="relative">{initialsOf(seat.worker.name)}</span>
            </span>
        );
    }
    if (seat.state === 'expected' && seat.worker) {
        return (
            <span
                className={`${FACE} border-2 border-dashed border-warning text-[11px] text-warning`}
            >
                {initialsOf(seat.worker.name)}
            </span>
        );
    }
    return (
        <span
            className={`${FACE} border-[1.5px] border-dashed border-line-strong text-[10px] font-normal text-ink-subtle`}
        >
            {seat.state === 'off' ? 'вимк.' : 'вільно'}
        </span>
    );
}

/**
 * The line under a face: the sitter's short name on a dark tab that overlaps
 * the circle, «чекаємо» under a planned-but-empty table, and an empty line of
 * the same height under a free one so every tile in a row is one height. It
 * lives in the tile's flow, not hung off the circle, so a narrow tile cuts a
 * long name inside itself instead of drawing it over its neighbour.
 */
function SeatCaption({ seat }: { seat: HallSeat }) {
    const box = 'relative -mt-[7px] h-[15px] max-w-full';
    if (seat.state === 'seated' && seat.worker) {
        return (
            <span
                className={`${box} truncate whitespace-nowrap rounded-sm bg-ink/80 px-1 text-[10.5px] font-semibold leading-[15px] text-canvas`}
            >
                {seatName(seat.worker.name)}
            </span>
        );
    }
    if (seat.state === 'expected' && seat.worker) {
        return (
            <span
                className={`${box} truncate whitespace-nowrap text-[10.5px] font-semibold leading-[15px] text-warning`}
            >
                чекаємо
            </span>
        );
    }
    return <span aria-hidden="true" className={box} />;
}

function SeatTile({
    seat,
    color,
    onPersonClick,
}: {
    seat: HallSeat;
    color: HallZone['color'];
    onPersonClick?: ((workerId: number) => void) | undefined;
}) {
    const tile =
        'flex min-w-0 flex-col items-center rounded-md border border-line bg-surface px-0.5 pb-1 pt-1.5';
    const face = (
        <>
            <SeatFace seat={seat} color={color} />
            <SeatCaption seat={seat} />
            <b className="mt-0.5 max-w-full truncate text-[11px] font-semibold text-ink-muted">
                {seat.label}
            </b>
        </>
    );
    const who = seat.worker;
    // A masked sitter has no card this reader may open («Ж-15c»): plain text.
    const personId = who?.id ?? null;
    if (who && personId !== null && onPersonClick) {
        const words =
            seat.state === 'expected'
                ? `Відкрити картку: ${who.name}, очікується за столом «${seat.label}»`
                : `Відкрити картку: ${who.name}, за столом «${seat.label}»`;
        return (
            <li className="min-w-0">
                <button
                    type="button"
                    aria-label={words}
                    onClick={() => onPersonClick(personId)}
                    className={`${tile} w-full hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent`}
                >
                    {face}
                </button>
            </li>
        );
    }
    return <li className={tile}>{face}</li>;
}

/** The zones two by two: the last one alone when their count is odd. */
function pairs<T>(zones: readonly T[]): T[][] {
    const rows: T[][] = [];
    for (let i = 0; i < zones.length; i += 2) rows.push(zones.slice(i, i + 2));
    return rows;
}

function ZoneCard({
    zone,
    onPersonClick,
}: {
    zone: HallZone;
    onPersonClick?: ((workerId: number) => void) | undefined;
}) {
    // Beside its pair a zone takes width by its tables, so a row of four and a
    // row of eight both stay one row of tiles where the window allows it.
    const grow = { '--grow': String(Math.max(zone.seats.length, 1)) } as CSSProperties;
    return (
        <section
            aria-label={`${zone.name}: сидять ${String(zone.seated)} з ${String(zone.active)}`}
            style={grow}
            className="relative flex min-w-0 flex-col gap-1.5 overflow-hidden rounded-lg border border-line px-2 pb-2 pt-2 sm:[flex:var(--grow)_1_0%]"
        >
            {/* The zone's own tint, at the strength the hall plan washes it with. */}
            <span
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 opacity-[0.09]"
                style={{ background: tintVar(zone.color) }}
            />
            <h3 className="relative m-0 flex items-center gap-2 text-[14px] font-bold text-ink">
                <i
                    aria-hidden="true"
                    className="block h-2.5 w-2.5 rounded-[3px]"
                    style={{ background: tintVar(zone.color) }}
                />
                {zone.name}
                <span className="ml-auto text-[13px] font-semibold text-ink-muted tabular-nums">
                    {zone.seated} з {zone.active}
                </span>
            </h3>
            <ul className="relative m-0 grid list-none grid-cols-[repeat(auto-fit,minmax(50px,1fr))] gap-1 p-0">
                {zone.seats.map((seat) => (
                    <SeatTile
                        key={seat.tableId}
                        seat={seat}
                        color={zone.color}
                        onPersonClick={onPersonClick}
                    />
                ))}
            </ul>
        </section>
    );
}

// ------------------------------------------------------------- the people

function PersonRow({
    person,
    side,
    tone,
    onPersonClick,
}: {
    person: ExpectedPerson;
    side: string;
    tone: 'info' | 'warning' | 'muted';
    onPersonClick?: ((workerId: number) => void) | undefined;
}) {
    const toneClass =
        tone === 'info' ? 'text-info' : tone === 'warning' ? 'text-warning' : 'text-ink-subtle';
    const name = onPersonClick ? (
        <button
            type="button"
            onClick={() => onPersonClick(person.workerId)}
            className="truncate text-left text-[14px] font-semibold text-ink hover:underline focus-visible:outline-2 focus-visible:outline-accent"
        >
            {person.name}
        </button>
    ) : (
        <b className="truncate text-[14px] font-semibold text-ink">{person.name}</b>
    );
    return (
        <li className="flex min-w-0 items-center gap-3 border-t border-line px-4 py-2 first:border-t-0 [@media(max-height:820px)]:py-1">
            <div className="flex min-w-0 flex-1 flex-col">
                {name}
                {person.table && (
                    <span className="truncate text-[12.5px] text-ink-muted">
                        за планом {person.table}
                    </span>
                )}
            </div>
            <span className={`shrink-0 text-[12.5px] font-semibold tabular-nums ${toneClass}`}>
                {side}
            </span>
        </li>
    );
}

const SUBHEAD =
    'm-0 px-4 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-[0.06em] text-ink-subtle';

/**
 * «Очікуються, ще не сіли»: the people the day's plan put at a table who sit
 * nowhere yet, split by the door — through it with the time, or not yet.
 * With a silent door the split is not known, and the card says why instead
 * of drawing «Не приходили» over people who may well be inside.
 */
function ExpectedCard({
    expected,
    doorConnected,
    doorFailed,
    onPersonClick,
}: {
    expected: ExpectedPerson[];
    doorConnected: boolean;
    doorFailed: boolean;
    onPersonClick?: ((workerId: number) => void) | undefined;
}) {
    const through = expected.filter((p) => p.doorAt !== null);
    const notYet = expected.filter((p) => p.doorAt === null);
    return (
        <section
            aria-label="Очікуються, ще не сіли"
            className="flex max-h-[60%] min-h-0 shrink-0 flex-col overflow-hidden rounded-lg border border-line bg-surface"
        >
            <div className="flex items-center gap-3 px-4 pb-1 pt-3">
                <h2 className="m-0 text-[15px] font-bold text-ink">Очікуються, ще не сіли</h2>
                {expected.length > 0 && (
                    <span className="ml-auto">
                        <Badge tone="warning">{count(expected.length)}</Badge>
                    </span>
                )}
            </div>
            {expected.length === 0 ? (
                <CardNote>Усі, кого план поставив за стіл, уже сидять.</CardNote>
            ) : doorConnected ? (
                <div className="min-h-0 overflow-y-auto">
                    {through.length > 0 && (
                        <>
                            <p className={SUBHEAD}>Пройшли прохідну · {count(through.length)}</p>
                            <ul className="m-0 list-none p-0">
                                {through.map((p) => (
                                    <PersonRow
                                        key={p.workerId}
                                        person={p}
                                        side={kyivClock(p.doorAt)}
                                        tone="info"
                                        onPersonClick={onPersonClick}
                                    />
                                ))}
                            </ul>
                        </>
                    )}
                    {notYet.length > 0 && (
                        <>
                            <p className={SUBHEAD}>Не приходили · {count(notYet.length)}</p>
                            <ul className="m-0 list-none p-0">
                                {notYet.map((p) => (
                                    <PersonRow
                                        key={p.workerId}
                                        person={p}
                                        side="немає"
                                        tone="warning"
                                        onPersonClick={onPersonClick}
                                    />
                                ))}
                            </ul>
                        </>
                    )}
                </div>
            ) : (
                <div className="min-h-0 overflow-y-auto">
                    <p className="m-0 px-4 pb-1 pt-1 text-[13px] font-semibold text-warning">
                        {doorFailed ? 'Прохідна не відповіла' : 'Прохідна не підключена'}
                    </p>
                    <p className="m-0 px-4 pb-2 text-[12.5px] text-ink-muted">
                        Хто пройшов, а хто ні, не видно - нижче всі, кого чекають за планом.
                    </p>
                    <ul className="m-0 list-none p-0">
                        {expected.map((p) => (
                            <PersonRow
                                key={p.workerId}
                                person={p}
                                side=""
                                tone="muted"
                                onPersonClick={onPersonClick}
                            />
                        ))}
                    </ul>
                </div>
            )}
        </section>
    );
}

// --------------------------------------------------------------- the door

/**
 * «вхід · прохідна» at the entrance, laid over the plan the way S7 writes it.
 * It follows the camera — the plan point to the canvas pixel is
 * `(p − view) × scale` — and sits on the inside of the wall: above a door in
 * the lower half of the hall, below one in the upper half.
 */
function EntranceLabel({
    entrance,
    view,
    box,
}: {
    entrance: Entrance;
    view: HallView;
    box: ReturnType<typeof bounds>;
}) {
    const left = (entrance.x - view.x) * view.scale;
    const top = (entrance.y - view.y) * view.scale;
    const lower = box ? entrance.y > box.y + box.h / 2 : true;
    return (
        <span
            data-testid="hall-entrance"
            className={`pointer-events-none absolute z-10 -translate-x-1/2 whitespace-nowrap rounded-sm bg-surface/90 px-1 text-[11px] font-semibold text-ink-muted ${lower ? '-translate-y-[calc(100%+6px)]' : 'translate-y-1.5'}`}
            style={{ left, top }}
        >
            {entrance.text}
        </span>
    );
}

// ---------------------------------------------------------------- the tab

/**
 * «Хто де сидить» («Р-27», S7 as approved): the zones as cards with every
 * table and its sitter, the header's three counts, the hall's real plan
 * under the cards, and beside them who is expected and the last seat events.
 * One `HallLive` — the same «Огляд» counts its hall line with.
 */
export default function WhoSitsWhere({
    workers,
    canViewProduction,
    rank,
    canViewActionLogs,
    onPersonClick,
    onOpenJournal,
}: WhoSitsWhereProps) {
    const reads = useHallLive(workers, canViewProduction, rank);
    const { live, hall, tables, plan, door, today } = reads;
    const logs = useQuery({
        queryKey: directorKeys.actionLogs(),
        queryFn: () => directorApi.getActionLogs(),
        enabled: canViewActionLogs,
        retry: false,
    });

    const items = useMemo(() => listOf(hall.data?.items), [hall.data]);
    const canvasTables = useMemo(
        () =>
            new Map<number, HallTable>(
                listOf(tables.data).map((t) => [
                    t.id,
                    {
                        code: t.code,
                        label_uk: t.label_uk,
                        station_kind: t.station_kind,
                        is_active: t.is_active,
                        binding: t.binding ? { full_name: t.binding.full_name } : null,
                    },
                ]),
            ),
        [tables.data],
    );

    // The left column is sized to the window; the zone cards take what they
    // need up to what leaves the plan its minimum, and the plan takes the rest.
    const columnRef = useRef<HTMLDivElement>(null);
    const column = useFitHeight(columnRef, PLAN_MIN + 160, live !== null);
    const frameRef = useRef<HTMLDivElement>(null);
    const frame = useBoxSize(frameRef, live !== null);
    // Framed to the drawing whenever the drawing or the frame changes size; a
    // pan or zoom in between is the reader's, until the next change.
    const frameKey = `${String(frame.width)}x${String(frame.height)}@${String(hall.dataUpdatedAt)}`;
    const fitted = useMemo(
        () => fitView(bounds(items), frame.width, frame.height),
        [items, frame.width, frame.height],
    );
    const [moved, setMoved] = useState<{ key: string; view: HallView } | null>(null);
    const view = moved?.key === frameKey ? moved.view : fitted;
    const entrance = useMemo(() => entranceOf(items), [items]);
    const box = useMemo(() => bounds(items), [items]);

    const events = useMemo(
        () =>
            canViewActionLogs
                ? seatEvents(listOf(tables.data), listOf(logs.data), door.data ?? null, today)
                : [],
        [canViewActionLogs, tables.data, logs.data, door.data, today],
    );
    // Beside a window-sized column the events show the newest that fit whole;
    // the rest are one click away in «Журнал».
    const eventsRef = useRef<HTMLUListElement>(null);
    const eventsFit = useRowsThatFit(
        eventsRef,
        `${String(column)}:${events.map((e) => e.source + e.at).join(',')}`,
    );

    if (!canViewProduction) {
        return (
            <div data-testid="who-sits-where">
                <CardNote>Схема залу й столи відкриваються з правом «Виробництво».</CardNote>
            </div>
        );
    }
    if (tables.isPending) {
        return (
            <div data-testid="who-sits-where" className="flex flex-col gap-3">
                <Skeleton lines={4} className="h-16 w-full" />
            </div>
        );
    }
    if (!live) {
        return (
            <div
                data-testid="who-sits-where"
                className="flex flex-col gap-2 rounded-lg border border-line bg-surface pt-3"
            >
                <CardNote tone="danger">
                    Сервер не відповів: столи й хто за ними не прочитано.
                </CardNote>
                <RetryButton onClick={() => void tables.refetch()} />
            </div>
        );
    }

    const asOf =
        tables.dataUpdatedAt > 0 ? kyivClock(new Date(tables.dataUpdatedAt).toISOString()) : null;
    const staleTables = tables.isError
        ? `Сервер не відповів - показано дані на ${asOf ?? '-'}`
        : null;
    const figure = 'whitespace-nowrap text-[14px] text-ink-muted';
    const big = 'mr-1.5 text-[24px] font-extrabold tracking-tight tabular-nums lg:text-[26px]';

    return (
        <div data-testid="who-sits-where" className="flex flex-col gap-3">
            <div className="flex flex-wrap items-baseline gap-x-6 gap-y-2">
                <p className="m-0 text-[13px] text-ink-muted tabular-nums">
                    {asOf ? `станом на ${asOf}` : 'зараз'}
                    {staleTables && (
                        <span className="ml-2 font-semibold text-warning">{staleTables}</span>
                    )}
                </p>
                <div
                    className="flex flex-wrap gap-x-3.5 gap-y-1 text-[12.5px] text-ink-muted"
                    aria-hidden="true"
                >
                    <span className="inline-flex items-center gap-1.5">
                        <i className="block h-3.5 w-3.5 rounded-full bg-ink-subtle" />
                        за столом
                    </span>
                    {live.expected && (
                        <span className="inline-flex items-center gap-1.5">
                            <i className="block h-3.5 w-3.5 rounded-full border-2 border-dashed border-warning" />
                            за планом, ще не сів
                        </span>
                    )}
                    <span className="inline-flex items-center gap-1.5">
                        <i className="block h-3.5 w-3.5 rounded-full border-[1.5px] border-dashed border-line-strong" />
                        вільно
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                        <i className="block h-2 w-4.5 rounded-[2px] bg-hall-brick" />
                        цегла
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                        <i className="block h-2 w-4.5 rounded-[2px] border-2 border-hall-glass" />
                        скло
                    </span>
                </div>
                <div
                    data-testid="hall-figures"
                    aria-label="Зараз у залі"
                    className="ml-auto flex flex-nowrap items-baseline gap-x-[22px]"
                >
                    <span className={figure}>
                        <b className={`${big} text-ink`}>{count(live.seated)}</b>сидять
                    </span>
                    <span className={figure}>
                        <b className={`${big} text-ink`}>{count(live.free)}</b>вільних
                    </span>
                    {live.expected && (
                        <span className={figure}>
                            <b className={`${big} text-warning`}>{count(live.expected.length)}</b>
                            очікуються
                        </span>
                    )}
                </div>
            </div>

            <div className="grid gap-3.5 lg:grid-cols-[minmax(0,1fr)_268px] [@media(min-width:1361px)]:lg:grid-cols-[minmax(0,1fr)_320px]">
                <div
                    ref={columnRef}
                    className="flex min-h-0 min-w-0 flex-col gap-3"
                    style={column !== null ? { height: column } : undefined}
                >
                    {live.zones.length === 0 ? (
                        <CardNote>
                            У залі ще немає столів - їх додають у конструкторі залу.
                        </CardNote>
                    ) : (
                        <div
                            data-testid="zone-cards"
                            className="flex shrink-0 flex-col gap-2.5 overflow-y-auto"
                            style={
                                column !== null ? { maxHeight: column - PLAN_MIN - 12 } : undefined
                            }
                        >
                            {/* Two to a row, in the hall's order, as the rooms stand. */}
                            {pairs(live.zones).map((pair) => (
                                <div
                                    key={pair.map((zone) => zone.key).join('+')}
                                    className="flex flex-col gap-2.5 sm:flex-row"
                                >
                                    {pair.map((zone) => (
                                        <ZoneCard
                                            key={zone.key}
                                            zone={zone}
                                            onPersonClick={onPersonClick}
                                        />
                                    ))}
                                </div>
                            ))}
                        </div>
                    )}
                    <div
                        ref={frameRef}
                        data-testid="hall-plan"
                        className={`relative overflow-hidden rounded-lg border border-line bg-surface ${column !== null ? 'min-h-0 flex-1' : 'h-[320px]'}`}
                    >
                        {hall.isPending ? (
                            <Skeleton className="h-full w-full" />
                        ) : hall.isError && !hall.data ? (
                            <div className="flex h-full flex-col items-start justify-center gap-2 pt-3">
                                <CardNote tone="danger">
                                    Сервер не відповів: схему залу не прочитано.
                                </CardNote>
                                <RetryButton onClick={() => void hall.refetch()} />
                            </div>
                        ) : items.length === 0 ? (
                            <div className="grid h-full place-items-center px-4 text-center text-[14px] text-ink-muted">
                                Зал не намальований - відкрийте конструктор залу.
                            </div>
                        ) : (
                            <HallCanvas
                                items={items}
                                tables={canvasTables}
                                selectedId={null}
                                editable={false}
                                view={view}
                                onView={(next) => setMoved({ key: frameKey, view: next })}
                                onSelect={(id) => {
                                    const item = items.find((it) => it.id === id);
                                    const tableId = item?.payload.workplace_id;
                                    const sitter =
                                        typeof tableId === 'number'
                                            ? listOf(tables.data).find((t) => t.id === tableId)
                                                  ?.binding
                                            : null;
                                    const personId = sitter?.worker_id ?? null;
                                    if (personId !== null) onPersonClick?.(personId);
                                }}
                                onChange={() => undefined}
                                label="План залу: хто за яким столом зараз."
                                idPrefix="who-sits"
                            />
                        )}
                        {entrance && items.length > 0 && !hall.isPending && (
                            <EntranceLabel entrance={entrance} view={view} box={box} />
                        )}
                    </div>
                </div>

                <aside
                    className="flex min-h-0 min-w-0 flex-col gap-3.5"
                    style={column !== null ? { height: column } : undefined}
                >
                    {live.expected ? (
                        <ExpectedCard
                            expected={live.expected}
                            doorConnected={live.doorConnected}
                            doorFailed={door.isError}
                            onPersonClick={onPersonClick}
                        />
                    ) : plan.isError ? (
                        <section className="rounded-lg border border-line bg-surface pt-3">
                            <CardNote tone="danger">
                                Сервер не відповів: план дня не прочитано, тож не видно, кого
                                чекають.
                            </CardNote>
                            <RetryButton onClick={() => void plan.refetch()} />
                        </section>
                    ) : null}

                    {canViewActionLogs && (
                        <section
                            aria-label="Останні події"
                            className="flex min-h-0 flex-col overflow-hidden rounded-lg border border-line bg-surface"
                        >
                            <div className="flex items-center gap-3 px-4 pb-1 pt-3">
                                <h2 className="m-0 text-[15px] font-bold text-ink">
                                    Останні події
                                </h2>
                                {onOpenJournal && (
                                    <span className="ml-auto">
                                        <CardLink label="Журнал" onClick={onOpenJournal} />
                                    </span>
                                )}
                            </div>
                            {events.length === 0 ? (
                                <CardNote>Сьогодні за столи ще ніхто не сідав.</CardNote>
                            ) : (
                                <ul
                                    ref={eventsRef}
                                    className={`m-0 min-h-0 list-none p-0 ${column !== null ? 'overflow-hidden' : 'overflow-y-auto'}`}
                                >
                                    {events.map((event, index) => {
                                        const past =
                                            column !== null &&
                                            eventsFit !== null &&
                                            index >= eventsFit;
                                        return (
                                            <li
                                                key={`${event.source}-${event.at}-${event.who}`}
                                                aria-hidden={past ? true : undefined}
                                                className={`${past ? 'invisible ' : ''}flex gap-3 border-t border-line px-4 py-2 text-[13.5px] leading-snug first:border-t-0 [@media(max-height:820px)]:gap-2 [@media(max-height:820px)]:px-3 [@media(max-height:820px)]:py-1 [@media(max-height:820px)]:text-[12.5px]`}
                                            >
                                                <span className="w-10 shrink-0 text-ink-subtle tabular-nums">
                                                    {kyivClock(event.at)}
                                                </span>
                                                <span className="min-w-0">
                                                    <b className="font-semibold text-ink">
                                                        {event.who}
                                                    </b>{' '}
                                                    {event.text}
                                                </span>
                                            </li>
                                        );
                                    })}
                                </ul>
                            )}
                        </section>
                    )}
                </aside>
            </div>
        </div>
    );
}
