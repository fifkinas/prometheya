import { useMemo, useRef, useState } from 'react';

import type { FloorLive, FloorTable } from '@/api/floor.api';
import HallCanvas, { type HallTable } from '@/features/hall/HallCanvas';
import { bounds, fitView, zoneAt, type HallView } from '@/features/hall/hallCodes';
import { CardNote, OverviewCard } from '@/features/panel-overview/parts';
import { count } from '@/features/panel-overview/overviewWords';
import { useBoxSize } from '@/features/panel-overview/useFitHeight';

import FloorFrame from './FloorFrame';

/**
 * Below this zoom a table's two small lines (the sitter and the count, «спаяно 46») are
 * drawn under 9 px — 11 px lines scaled by 0.8 — and stop being read. There
 * the plan keeps one line and the switch «Імена · Штуки» says which.
 */
export const TWO_LINES_MIN_SCALE = 0.8;

export type FloorLine = 'names' | 'counts';

/** «спаяно 46», or null when the table made nothing today. */
export const madeWords = (table: Pick<FloorTable, 'made' | 'made_word'>): string | null =>
    table.made_word && table.made > 0 ? `${table.made_word} ${count(table.made)}` : null;

/** The active tables by the zone each stands in, in the server's table order. */
function byZone(data: FloorLive): { zone: string; tables: FloorTable[] }[] {
    const items = data.hall.items;
    const groups = new Map<string, FloorTable[]>();
    for (const table of data.hall.tables) {
        if (!table.is_active) continue;
        const item = items.find((it) => it.payload.workplace_id === table.id);
        const zone = item ? zoneAt(items, item.x + item.w / 2, item.y + item.h / 2) : null;
        const name = zone?.payload.label ?? (zone ? 'Зона' : 'Інші столи');
        groups.set(name, [...(groups.get(name) ?? []), table]);
    }
    return [...groups].map(([zone, tables]) => ({ zone, tables }));
}

function TableTile({ table }: { table: FloorTable }) {
    const made = madeWords(table);
    return (
        <li
            data-testid="floor-tile"
            className="flex min-w-0 flex-col gap-0.5 rounded-md border border-line bg-surface px-2.5 py-2"
        >
            <span className="truncate text-[12px] font-semibold text-ink-muted tabular-nums">
                {table.code}
            </span>
            <span
                className={`truncate text-[14px] font-semibold ${table.person ? 'text-ink' : 'text-ink-subtle'}`}
            >
                {table.person ?? 'вільно'}
            </span>
            <span className="truncate text-[13px] text-ink tabular-nums">{made ?? '—'}</span>
            {table.article && (
                <span className="truncate text-[12px] text-ink-muted">{table.article}</span>
            )}
        </li>
    );
}

function LineSwitch({ line, onLine }: { line: FloorLine; onLine: (next: FloorLine) => void }) {
    const option = (value: FloorLine, label: string) => (
        <button
            type="button"
            aria-pressed={line === value}
            onClick={() => onLine(value)}
            className={`px-3 py-1 text-[13px] font-semibold focus-visible:outline-2 focus-visible:outline-accent ${line === value ? 'bg-accent text-on-accent' : 'text-ink hover:bg-surface-hover'}`}
        >
            {label}
        </button>
    );
    return (
        <div
            role="group"
            aria-label="Що показувати на столах плану"
            className="inline-flex overflow-hidden rounded-md border border-line-strong bg-surface"
        >
            {option('names', 'Імена')}
            {option('counts', 'Штуки')}
        </div>
    );
}

function HallBody({ data }: { data: FloorLive }) {
    const items = data.hall.items;
    const [line, setLine] = useState<FloorLine>('names');
    const frameRef = useRef<HTMLDivElement>(null);
    const frame = useBoxSize(frameRef);
    const box = useMemo(() => bounds(items), [items]);
    const frameKey = `${String(frame.width)}x${String(frame.height)}`;
    const fitted = useMemo(
        () => fitView(box, frame.width, frame.height),
        [box, frame.width, frame.height],
    );
    const [moved, setMoved] = useState<{ key: string; view: HallView } | null>(null);
    const view = moved?.key === frameKey ? moved.view : fitted;
    const oneLine = view.scale < TWO_LINES_MIN_SCALE;

    const tables = useMemo(
        () =>
            new Map<number, HallTable>(
                data.hall.tables.map((t) => [
                    t.id,
                    {
                        code: t.code,
                        label_uk: t.label_uk,
                        station_kind: t.station_kind,
                        is_active: t.is_active,
                        binding: t.person ? { full_name: t.person } : null,
                        made: madeWords(t),
                        ...(oneLine && { line }),
                    },
                ]),
            ),
        [data.hall.tables, oneLine, line],
    );
    const zones = useMemo(() => byZone(data), [data]);
    const seated = data.hall.tables.filter((t) => t.is_active && t.person).length;
    // Tables, not pieces: a sum over stages would add soldered to assembled.
    const working = data.hall.tables.filter((t) => t.made > 0).length;

    return (
        <div className="flex flex-col gap-3.5">
            <div className="flex flex-wrap items-baseline gap-x-[22px] gap-y-1 text-[14px] text-ink-muted">
                <span>
                    <b className="mr-1.5 text-[24px] font-extrabold tabular-nums text-ink">
                        {count(seated)}
                    </b>
                    сидять
                </span>
                <span>
                    <b className="mr-1.5 text-[24px] font-extrabold tabular-nums text-ink">
                        {count(working)}
                    </b>
                    столів працювали сьогодні
                </span>
            </div>

            {zones.length === 0 ? (
                <CardNote>У залі ще немає увімкнених столів.</CardNote>
            ) : (
                zones.map(({ zone, tables: zoneTables }) => (
                    <OverviewCard key={zone} id={`floor-zone-${zone}`} title={zone}>
                        <ul className="m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-1.5 px-3 pb-3 pt-0">
                            {zoneTables.map((table) => (
                                <TableTile key={table.id} table={table} />
                            ))}
                        </ul>
                    </OverviewCard>
                ))
            )}

            <OverviewCard
                id="floor-plan"
                title="План залу"
                aside={oneLine ? <LineSwitch line={line} onLine={setLine} /> : null}
            >
                <div
                    ref={frameRef}
                    data-testid="floor-plan"
                    className="relative mx-3 mb-3 h-[420px] overflow-hidden rounded-md border border-line"
                >
                    {items.length === 0 ? (
                        <div className="grid h-full place-items-center px-4 text-center text-[14px] text-ink-muted">
                            Зал ще не намальований.
                        </div>
                    ) : (
                        <HallCanvas
                            items={items}
                            tables={tables}
                            selectedId={null}
                            editable={false}
                            view={view}
                            onView={(next) => setMoved({ key: frameKey, view: next })}
                            onSelect={() => undefined}
                            onChange={() => undefined}
                            label="План залу: хто за яким столом і скільки зроблено сьогодні."
                            idPrefix="floor-hall"
                        />
                    )}
                </div>
            </OverviewCard>
        </div>
    );
}

/**
 * «Огляд › Зал» for the order partner («ЗВ-4»): each table as a tile — the
 * sitter's name and under it today's count with the stage word («спаяно 46»),
 * the article it was made for — and the hall plan with the same two lines.
 * Zoomed out so far that two lines no longer read, the plan keeps one, and
 * «Імена · Штуки» says which. Read-only: a tile opens nothing.
 */
export default function FloorHall() {
    return <FloorFrame testId="floor-hall">{(data) => <HallBody data={data} />}</FloorFrame>;
}
