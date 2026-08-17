import { useState, useMemo, useCallback, useEffect, useRef } from 'react';
import { useWindowVirtualizer } from '@tanstack/react-virtual';
import { AlertTriangle, EyeOff, MessageSquare, Users } from 'lucide-react';
import { Card, CardHeader } from '@/components/ui';
import { useWindowListOffset } from '@/hooks/useWindowListOffset';
import {
    ABSENCE_REASONS,
    ROSTER_STATE_FILTERS,
    formatTime,
    matchesStatusFilter,
    resolveAttendanceStatus,
    shortenName,
    type RosterStatusFilter,
} from '@/features/control-panel/sections/director.utils';
import { normalizeRoleKey, getRoleLabel } from '@/lib/roles';
import type { LiveAttendanceRow } from '@/api/director.api';
import type { StaffMember } from '@/api/admin.api';

interface RosterPanelProps {
    workers: StaffMember[];
    liveAttendance: LiveAttendanceRow[];
    onSelectWorker: (worker: StaffMember) => void;
    /**
     * Lifted to MainTab so the «На зміні» and «Відсутні» counters can drive it —
     * a counter has nothing to point at while the filter lives down here.
     */
    statusFilter: RosterStatusFilter;
    setStatusFilter: (filter: RosterStatusFilter) => void;
}

/* Entrance stagger runs 200 ms delay (item 8) + 200 ms animation; the guard
   flips after both so removing .stagger-item is visually inert. */
const ENTRANCE_MS = 500;

/**
 * Mirrors the card grid's Tailwind breakpoints (md:grid-cols-2 lg:grid-cols-3).
 * The virtualizer chunks the roster into rows, and the chunk width must agree
 * with what CSS actually renders — so the row grid takes an inline column
 * count driven by this number instead of breakpoint classes.
 */
const getColumns = () =>
    window.matchMedia('(min-width: 1024px)').matches
        ? 3
        : window.matchMedia('(min-width: 768px)').matches
          ? 2
          : 1;

/**
 * The starting guess for a card row (content + row gap), corrected by
 * measureElement. It is only a seed: once a row has been measured, the last
 * measured height becomes the estimate for the rows nobody has looked at yet.
 * A single fixed number was wrong by a lot for a card carrying a foreman's
 * comment, and every unmeasured row below the fold inherited that error.
 */
const ESTIMATED_ROW_PX = 170;

/** The «Персонал та Явка» card: filters, worker cards, and the stealth section. */
export default function RosterPanel({
    workers,
    liveAttendance,
    onSelectWorker,
    statusFilter,
    setStatusFilter,
}: RosterPanelProps) {
    const [searchQuery, setSearchQuery] = useState('');
    const [selectedSpec, setSelectedSpec] = useState<string>('');

    // First-mount gate for the entrance stagger. The flip must be async (the
    // compiler lint rejects a bare setState in an effect body) and must land
    // after the animation has finished, or removing the class cancels it.
    const [entrance, setEntrance] = useState(true);
    useEffect(() => {
        const timer = setTimeout(() => setEntrance(false), ENTRANCE_MS);
        return () => clearTimeout(timer);
    }, []);

    const stealthWorkers = useMemo(() => workers.filter((w) => w.is_hidden), [workers]);

    /**
     * Attendance indexed by worker id — the single change that matters here.
     *
     * Five separate places did `liveAttendance.find(...)` per worker: the
     * absence filter, the conflict flag, the "already marked" flag, the sort
     * comparator, and the badge on every card. Inside a comparator that is a
     * linear scan per comparison, so sorting the roster cost O(n² log n) — and
     * it ran again on every render, meaning on every keystroke in the search
     * box and on every dashboard refresh, with the whole factory in the list.
     *
     * Keyed by id, not full_name: two workers sharing a name are two people.
     */
    const attendanceById = useMemo(() => {
        const map = new Map<number, LiveAttendanceRow>();
        for (const row of liveAttendance) map.set(row.worker_id, row);
        return map;
    }, [liveAttendance]);

    // Both helpers are wrapped so the memos below can list them as dependencies
    // honestly. Previously they were plain functions rebuilt on every render
    // and simply left out of the dependency arrays — which meant the memoized
    // lists could keep filtering by a search term the user had already changed.
    const filterWorkerList = useCallback(
        (list: StaffMember[]) => {
            let res = [...list];
            if (searchQuery) {
                const q = searchQuery.toLowerCase();
                res = res.filter(
                    (w) =>
                        w.full_name.toLowerCase().includes(q) ||
                        w.unique_code.includes(searchQuery),
                );
            }
            if (selectedSpec)
                res = res.filter((w) => normalizeRoleKey(w.specialization) === selectedSpec);

            // «Всі» is not a no-op filter that happens to pass everything: it
            // is the default, and it is the one the roster used to lack.
            if (statusFilter !== 'all') {
                res = res.filter((w) =>
                    matchesStatusFilter(
                        resolveAttendanceStatus(attendanceById.get(w.id)),
                        statusFilter,
                    ),
                );
            }
            return res;
        },
        [searchQuery, selectedSpec, statusFilter, attendanceById],
    );

    const sortWorkers = useCallback(
        (a: StaffMember, b: StaffMember) => {
            const recordA = attendanceById.get(a.id);
            const recordB = attendanceById.get(b.id);

            const conflictA = recordA?.has_conflict ? 1 : 0;
            const conflictB = recordB?.has_conflict ? 1 : 0;
            if (conflictA !== conflictB) return conflictB - conflictA;

            // Unmarked BEFORE marked (owner requirement): a person nobody has
            // decided about yet — e.g. after «Скинути явку» — must sit at the
            // top of the list, not sink below the settled rows.
            const markedA = recordA && recordA.marks.length > 0 ? 1 : 0;
            const markedB = recordB && recordB.marks.length > 0 ? 1 : 0;
            if (markedA !== markedB) return markedA - markedB;

            // spec_order ships from the backend: the director's drag-order of
            // «Довідник посад», the same rank every report sorts by.
            return (a.spec_order ?? 9999) - (b.spec_order ?? 9999);
        },
        [attendanceById],
    );

    const filteredActiveWorkers = useMemo(
        () => filterWorkerList(workers.filter((w) => !w.is_hidden)).sort(sortWorkers),
        [workers, filterWorkerList, sortWorkers],
    );
    const filteredStealthWorkers = useMemo(
        () =>
            filterWorkerList(stealthWorkers).sort((a, b) =>
                (a.full_name || '').localeCompare(b.full_name || ''),
            ),
        [stealthWorkers, filterWorkerList],
    );

    const uniqueSpecsRaw = useMemo(
        () =>
            Array.from(
                new Set(workers.map((w) => normalizeRoleKey(w.specialization)).filter(Boolean)),
            ),
        [workers],
    );

    // Only the cards near the viewport exist in the DOM (the AdminDashboard
    // roster pattern). The whole factory used to render at once, and every
    // dashboard push re-rendered all of it — the tablet's scroll stutter came
    // from here. The grid is virtualized by ROW: each virtual item is one
    // grid row of `columns` cards, because heights only line up per row.
    const [columns, setColumns] = useState(getColumns);
    useEffect(() => {
        const onResize = () => setColumns(getColumns());
        window.addEventListener('resize', onResize);
        return () => window.removeEventListener('resize', onResize);
    }, []);

    const rows = useMemo(() => {
        const chunked: StaffMember[][] = [];
        for (let i = 0; i < filteredActiveWorkers.length; i += columns) {
            chunked.push(filteredActiveWorkers.slice(i, i + columns));
        }
        return chunked;
    }, [filteredActiveWorkers, columns]);

    // The list scrolls with the page, so window virtualization needs to know
    // where it starts — and needs to be told again every time anything above
    // it reflows, which is most of this screen. See the hook's own comment.
    const listRef = useRef<HTMLDivElement>(null);
    const hasRows = filteredActiveWorkers.length > 0;
    const listOffset = useWindowListOffset(listRef, hasRows);

    // Grows towards the real thing as rows are measured; see ESTIMATED_ROW_PX.
    const rowHeightGuess = useRef(ESTIMATED_ROW_PX);

    const virtualizer = useWindowVirtualizer({
        count: rows.length,
        estimateSize: () => rowHeightGuess.current,
        overscan: 4,
        scrollMargin: listOffset,
        // The column count belongs IN the key, not only in `count`. Measured
        // heights are cached under getItemKey(index), and the cache survives a
        // change of `count` — so after the grid reflowed 3 → 2 columns (which
        // browser zoom does, by crossing the 1024/768 breakpoints), row 5 held
        // different people while the virtualizer still believed the old row 5's
        // height. Every row below it was then placed from that lie. Keying by
        // column count makes the lookup miss and fall back to the estimate,
        // and keeps the 3-column heights for when the zoom goes back.
        getItemKey: useCallback((index: number) => `${columns}:${index}`, [columns]),
    });
    const virtualRows = virtualizer.getVirtualItems();

    /** measureElement, plus the sample that feeds estimateSize. */
    const measureRow = useCallback(
        (el: HTMLElement | null) => {
            if (el) {
                const height = el.getBoundingClientRect().height;
                if (height > 0) rowHeightGuess.current = height;
            }
            virtualizer.measureElement(el);
        },
        [virtualizer],
    );

    // Status chips are dot + label (icons.md): the dot carries the tone token.
    const noMarkChip = (
        <span className="flex items-center gap-1.5 text-xs font-semibold text-ink-subtle">
            <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-line-strong" />
            Не починав
        </span>
    );

    // The shift is still a draft, so «Показати чернетки» must be on: the number
    // can change with the foreman's next autosave and is not his final word.
    const preliminaryChip = (
        <span className="rounded bg-accent/10 px-1 text-[10px] font-semibold text-accent-text">
            Попередньо
        </span>
    );

    /**
     * The chip on a worker card. What the status *is* comes from
     * resolveAttendanceStatus (shared with the HR calendar); this only paints it.
     */
    const getAttendanceStatus = (workerId: number) => {
        const status = resolveAttendanceStatus(attendanceById.get(workerId));
        const { commentTip } = status;

        if (status.kind === 'unmarked') {
            return { badge: noMarkChip, marker: null, commentTip };
        }

        if (status.kind === 'absent') {
            return {
                badge: (
                    <span
                        className={`flex items-center gap-1.5 text-xs font-semibold ${status.reason?.color ?? 'text-danger'}`}
                    >
                        <span
                            aria-hidden="true"
                            className={`h-1.5 w-1.5 rounded-full ${status.reason?.dot ?? 'bg-danger'}`}
                        />
                        {status.reason?.label ?? 'Прогул'}
                        {status.isPreliminary && preliminaryChip}
                    </span>
                ),
                marker: status.foreman,
                commentTip,
            };
        }

        return {
            badge: (
                <span
                    className={`flex items-center gap-1.5 text-xs font-semibold ${status.isStandard ? 'text-success' : 'text-accent-text'}`}
                >
                    <span
                        aria-hidden="true"
                        className={`h-1.5 w-1.5 rounded-full ${status.isStandard ? 'bg-success' : 'bg-accent'}`}
                    />
                    {formatTime(status.hours, status.minutes)}
                    {/* The foreman's own submit-generated presence: any manual
                        mark outranks it in the merge, so the director should
                        see it is a default, not a person's judgement. */}
                    {status.mark?.is_auto && (
                        <span className="rounded bg-surface-raised px-1 text-[10px] font-semibold text-ink-subtle">
                            Авто
                        </span>
                    )}
                    {status.isPreliminary && preliminaryChip}
                </span>
            ),
            marker: status.foreman,
            commentTip,
        };
    };

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Users size={16} aria-hidden="true" />
                        Персонал та явка
                    </span>
                }
            />
            <div className="mb-6">
                <div className="flex flex-wrap items-center gap-3 w-full">
                    {/* Both filters were unlabelled: a dropdown and a text box
                        with no name between them, and the placeholder
                        disappears the moment anything is typed. The date that
                        used to sit here moved to «Дані за день» above — it
                        drives the HR calendar and the counters too, and
                        hiding it inside this one card said otherwise. */}
                    {/* min-w-0: the select carries an intrinsic width from its
                        widest option, «Старший зварювальник», so on a phone it
                        refused to shrink and ran past the card's edge. */}
                    <select
                        aria-label="Посада"
                        value={selectedSpec}
                        onChange={(e) => setSelectedSpec(e.target.value)}
                        className="min-w-0 max-w-full px-4 py-3 rounded-lg bg-surface-raised/50 text-ink border border-line-strong outline-none focus:border-accent text-sm font-semibold transition-colors appearance-none cursor-pointer shadow-sm"
                    >
                        <option value="">Всі посади</option>
                        {uniqueSpecsRaw.map((s) => (
                            <option key={s} value={s}>
                                {getRoleLabel(s)}
                            </option>
                        ))}
                    </select>
                    <input
                        type="text"
                        aria-label="Пошук працівника за іменем або номером"
                        placeholder="Пошук (Ім'я, ID)…"
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        className="flex-1 min-w-[200px] px-4 py-3 rounded-lg bg-surface-raised/50 text-ink border border-line-strong outline-none focus:border-accent text-sm font-semibold transition-colors shadow-sm"
                    />
                </div>
            </div>

            {/* Three states, then the four reasons that refine «Відсутні». The
                row used to be reasons only, with the reset button labelled
                «Всі відсутні» — so the whole card read as a list of absentees
                and there was no way to ask for the people who are here. */}
            <div
                role="group"
                aria-label="Фільтр за явкою"
                className="mb-6 flex flex-wrap items-center gap-2"
            >
                {ROSTER_STATE_FILTERS.map((f) => (
                    <button
                        key={f.id}
                        type="button"
                        onClick={() => setStatusFilter(f.id)}
                        aria-pressed={statusFilter === f.id}
                        className={`rounded-full border px-3 py-1 text-sm font-semibold transition-colors duration-100 ${statusFilter === f.id ? 'border-line-strong bg-surface-hover text-ink' : 'border-transparent text-ink-muted hover:bg-surface-hover hover:text-ink'}`}
                    >
                        {f.label}
                    </button>
                ))}
                <span aria-hidden="true" className="h-5 w-px bg-line" />
                {ABSENCE_REASONS.map((f) => (
                    <button
                        key={f.id}
                        type="button"
                        onClick={() => setStatusFilter(f.id)}
                        aria-pressed={statusFilter === f.id}
                        className={`rounded-full border px-3 py-1 text-sm font-semibold transition-colors duration-100 ${statusFilter === f.id ? `${f.bg} ${f.color} ${f.border}` : 'border-transparent text-ink-muted hover:bg-surface-hover hover:text-ink'}`}
                    >
                        {f.label}
                    </button>
                ))}
            </div>

            {filteredActiveWorkers.length === 0 ? (
                <div className="text-ink-subtle text-center p-10 font-semibold text-sm">
                    Співробітників не знайдено
                </div>
            ) : (
                <div
                    ref={listRef}
                    style={{ height: virtualizer.getTotalSize(), position: 'relative' }}
                >
                    {virtualRows.map((virtualRow) => {
                        const rowWorkers = rows[virtualRow.index];
                        if (!rowWorkers) return null;
                        return (
                            <div
                                key={virtualRow.key}
                                data-index={virtualRow.index}
                                ref={measureRow}
                                // pb-4 carries the old grid's row gap, so the
                                // measured row height already includes it.
                                className="absolute left-0 top-0 w-full pb-4"
                                style={{
                                    // options.scrollMargin, not the local
                                    // variable: identical by construction, but
                                    // this way the render and the virtualizer
                                    // cannot disagree for even one frame, and
                                    // the dependency is visible in the code.
                                    transform: `translateY(${virtualRow.start - virtualizer.options.scrollMargin}px)`,
                                }}
                            >
                                <div
                                    className="grid gap-4"
                                    style={{
                                        gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
                                    }}
                                >
                                    {rowWorkers.map((w, colIndex) => {
                                        const index = virtualRow.index * columns + colIndex;
                                        const { badge, marker, commentTip } = getAttendanceStatus(
                                            w.id,
                                        );
                                        const record = attendanceById.get(w.id);
                                        const hasConflict = record?.has_conflict || false;

                                        return (
                                            // <button>, not <div onClick>: the card opens the
                                            // worker's profile, so it is an action, not text.
                                            // It used to be unreachable from the keyboard, and a
                                            // screen reader did not announce that it could be
                                            // pressed at all.
                                            <button
                                                key={w.id}
                                                type="button"
                                                onClick={() => onSelectWorker(w)}
                                                aria-label={`Відкрити досьє: ${w.full_name}`}
                                                style={
                                                    entrance
                                                        ? {
                                                              animationDelay: `${Math.min(index, 8) * 25}ms`,
                                                          }
                                                        : undefined
                                                }
                                                // The Card-interactive treatment, kept on a real
                                                // <button> so the card stays keyboard-reachable.
                                                className={`${entrance ? 'stagger-item ' : ''}flex cursor-pointer flex-col rounded-lg border bg-surface p-5 text-left transition-[border-color,transform,box-shadow] duration-100 ease-swift hover:-translate-y-px hover:shadow-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${hasConflict ? 'border-danger/30' : 'border-line hover:border-line-strong'}`}
                                            >
                                                <span className="mb-5 flex w-full items-start justify-between gap-3">
                                                    {/* The two markers below used to live INSIDE the
                                                        truncating span, which carries white-space:nowrap
                                                        and overflow:hidden — so «Конфлікт даних» was
                                                        clipped by the very rule meant for the name.
                                                        Truncation now applies to the name alone. */}
                                                    <span className="flex min-w-0 flex-col gap-2">
                                                        <span className="truncate text-sm font-semibold leading-tight text-ink">
                                                            {w.full_name}
                                                        </span>
                                                        {hasConflict && (
                                                            <span className="flex items-center gap-1 text-xs text-danger">
                                                                <AlertTriangle
                                                                    size={14}
                                                                    aria-hidden="true"
                                                                    className="shrink-0"
                                                                />
                                                                Конфлікт даних
                                                            </span>
                                                        )}
                                                        {/* Level-1 stealth keeps the card in this grid but
                                            hides the person from «Статуси бригадирів» —
                                            without a cue the director can't tell why. */}
                                                        {w.is_hidden_from_status && (
                                                            <span className="flex items-center gap-1 text-xs text-accent-text">
                                                                <EyeOff
                                                                    size={14}
                                                                    aria-hidden="true"
                                                                    className="shrink-0"
                                                                />
                                                                Стелс 1
                                                            </span>
                                                        )}
                                                    </span>
                                                    <span className="flex shrink-0 items-center gap-1.5">
                                                        {commentTip && (
                                                            <MessageSquare
                                                                size={14}
                                                                aria-hidden="true"
                                                                fill="currentColor"
                                                                className="text-accent-text"
                                                            />
                                                        )}
                                                        {badge}
                                                    </span>
                                                </span>
                                                <span className="mt-auto flex w-full flex-col gap-1.5">
                                                    <span className="truncate overline">
                                                        {getRoleLabel(w.specialization)}
                                                    </span>
                                                    <span
                                                        className={`truncate text-xs text-ink-subtle ${marker ? 'visible' : 'invisible'}`}
                                                    >
                                                        Відмітив:{' '}
                                                        <span className="text-ink">
                                                            {marker ? shortenName(marker) : 'Ніхто'}
                                                        </span>
                                                    </span>
                                                    {/* The note itself, not only an icon: the card
                                        is the director's first glance, and a note
                                        exists to be read. */}
                                                    {commentTip && (
                                                        <span className="whitespace-pre-line text-xs text-accent-text">
                                                            {commentTip}
                                                        </span>
                                                    )}
                                                </span>
                                            </button>
                                        );
                                    })}
                                </div>
                            </div>
                        );
                    })}
                </div>
            )}

            {filteredStealthWorkers.length > 0 && (
                <div className="mt-10 pt-8 border-t border-line-strong">
                    <h3 className="text-xl font-semibold text-accent-text mb-6 flex items-center gap-3">
                        <EyeOff size={16} aria-hidden="true" />
                        Стелс-відділ
                        <span className="text-sm bg-accent/20 border border-accent/30 text-accent-text px-3 py-1 rounded-lg">
                            {filteredStealthWorkers.length}
                        </span>
                    </h3>
                    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 opacity-90 hover:opacity-100 transition-opacity">
                        {filteredStealthWorkers.map((w) => {
                            const { badge } = getAttendanceStatus(w.id);
                            const record = attendanceById.get(w.id);
                            const hasConflict = record?.has_conflict || false;

                            return (
                                <button
                                    key={w.id}
                                    type="button"
                                    onClick={() => onSelectWorker(w)}
                                    aria-label={`Відкрити досьє: ${w.full_name}`}
                                    className={`flex cursor-pointer flex-col rounded-lg border bg-surface p-5 text-left transition-[border-color,transform,box-shadow] duration-100 ease-swift hover:-translate-y-px hover:shadow-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${hasConflict ? 'border-danger/30' : 'border-accent/40 hover:border-accent'}`}
                                >
                                    <span className="mb-5 flex w-full items-start justify-between gap-3">
                                        <span className="truncate text-sm font-semibold leading-tight text-accent-text">
                                            {w.full_name}
                                            {hasConflict && (
                                                <span className="mt-2 flex items-center gap-1 text-xs text-danger">
                                                    <AlertTriangle size={14} aria-hidden="true" />
                                                    Конфлікт
                                                </span>
                                            )}
                                        </span>
                                        <span className="shrink-0">{badge}</span>
                                    </span>
                                    <span className="mt-auto flex w-full flex-col gap-1.5">
                                        <span className="truncate overline">
                                            {getRoleLabel(w.specialization)}
                                        </span>
                                        {/* Distinguish level 3 inside the stealth section:
                                            both levels live here, but only 3 stays on the
                                            «Статуси бригадирів» board. */}
                                        {w.show_in_status_when_hidden && (
                                            <span className="w-fit rounded-full bg-accent/15 px-2 py-0.5 text-xs font-semibold text-accent-text">
                                                Стелс 3 — видимий у статусах
                                            </span>
                                        )}
                                    </span>
                                </button>
                            );
                        })}
                    </div>
                </div>
            )}
        </Card>
    );
}
