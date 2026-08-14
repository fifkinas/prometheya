import { useState, useMemo, useCallback, useEffect } from 'react';
import { AlertTriangle, EyeOff, Users } from 'lucide-react';
import { Card, CardHeader } from '@/components/ui';
import { shortenName, formatTime } from '@/features/control-panel/sections/director.utils';
import { ROLE_PRIORITY, normalizeRoleKey, getRoleLabel } from '@/lib/roles';
import type { LiveAttendanceRow } from '@/api/director.api';
import type { StaffMember } from '@/api/admin.api';

interface RosterPanelProps {
    workers: StaffMember[];
    liveAttendance: LiveAttendanceRow[];
    attDate: string;
    setAttDate: (date: string) => void;
    onSelectWorker: (worker: StaffMember) => void;
}

/* Entrance stagger runs 200 ms delay (item 8) + 200 ms animation; the guard
   flips after both so removing .stagger-item is visually inert. */
const ENTRANCE_MS = 500;

const ABSENCE_FILTERS = [
    {
        id: 'sick',
        label: 'Лікарняний',
        color: 'text-info',
        bg: 'bg-info/10',
        border: 'border-info/30',
        dot: 'bg-info',
    },
    {
        id: 'vacation',
        label: 'Відпустка',
        color: 'text-success',
        bg: 'bg-success/10',
        border: 'border-success/30',
        dot: 'bg-success',
    },
    {
        id: 'personal',
        label: 'Відгул',
        color: 'text-accent-text',
        bg: 'bg-accent/10',
        border: 'border-accent/30',
        dot: 'bg-accent',
    },
    {
        id: 'truancy',
        label: 'Прогул',
        color: 'text-danger',
        bg: 'bg-danger/15',
        border: 'border-danger/30',
        dot: 'bg-danger',
    },
];

/** The «Персонал та Явка» card: filters, worker cards, and the stealth section. */
export default function RosterPanel({
    workers,
    liveAttendance,
    attDate,
    setAttDate,
    onSelectWorker,
}: RosterPanelProps) {
    const [searchQuery, setSearchQuery] = useState('');
    const [selectedSpec, setSelectedSpec] = useState<string>('');
    const [activeAbsenceFilter, setActiveAbsenceFilter] = useState<string | null>(null);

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

            if (activeAbsenceFilter) {
                res = res.filter((w) => {
                    const record = attendanceById.get(w.id);
                    const latestMark = record?.marks[0];
                    if (!latestMark || latestMark.is_present) return false;
                    const actualReason = latestMark.absence_reason || 'truancy';
                    return actualReason === activeAbsenceFilter;
                });
            }
            return res;
        },
        [searchQuery, selectedSpec, activeAbsenceFilter, attendanceById],
    );

    const sortWorkers = useCallback(
        (a: StaffMember, b: StaffMember) => {
            const recordA = attendanceById.get(a.id);
            const recordB = attendanceById.get(b.id);

            const conflictA = recordA?.has_conflict ? 1 : 0;
            const conflictB = recordB?.has_conflict ? 1 : 0;
            if (conflictA !== conflictB) return conflictB - conflictA;

            const markedA = recordA && recordA.marks.length > 0 ? 1 : 0;
            const markedB = recordB && recordB.marks.length > 0 ? 1 : 0;
            if (markedA !== markedB) return markedB - markedA;

            return (
                (ROLE_PRIORITY[normalizeRoleKey(a.specialization)] || 99) -
                (ROLE_PRIORITY[normalizeRoleKey(b.specialization)] || 99)
            );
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

    // Status chips are dot + label (icons.md): the dot carries the tone token.
    const noMarkChip = (
        <span className="flex items-center gap-1.5 text-xs font-semibold text-ink-subtle">
            <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-line-strong" />
            Не починав
        </span>
    );

    const getAttendanceStatus = (workerId: number) => {
        const record = attendanceById.get(workerId);
        if (!record || record.marks.length === 0) return { badge: noMarkChip, marker: null };

        const mark = record.marks[0];
        if (!mark) return { badge: noMarkChip, marker: null };
        const displayHours = mark.live_hours !== undefined ? mark.live_hours : mark.hours;
        const displayMinutes = mark.live_minutes !== undefined ? mark.live_minutes : mark.minutes;
        const isStandard = mark.hours >= 9;

        if (!mark.is_present) {
            const reasonKey = mark.absence_reason || 'truancy';
            const reasonData = ABSENCE_FILTERS.find((f) => f.id === reasonKey);
            const labelText = reasonData ? reasonData.label : 'Прогул';

            return {
                badge: (
                    <span
                        className={`flex items-center gap-1.5 text-xs font-semibold ${reasonData?.color ?? 'text-danger'}`}
                    >
                        <span
                            aria-hidden="true"
                            className={`h-1.5 w-1.5 rounded-full ${reasonData?.dot ?? 'bg-danger'}`}
                        />
                        {labelText}
                        {mark.is_preliminary && (
                            <span className="rounded bg-accent/10 px-1 text-[10px] font-semibold text-accent-text">
                                Попередньо
                            </span>
                        )}
                    </span>
                ),
                marker: mark.foreman,
            };
        }

        return {
            badge: (
                <span
                    className={`flex items-center gap-1.5 text-xs font-semibold ${isStandard ? 'text-success' : 'text-accent-text'}`}
                >
                    <span
                        aria-hidden="true"
                        className={`h-1.5 w-1.5 rounded-full ${isStandard ? 'bg-success' : 'bg-accent'}`}
                    />
                    {formatTime(displayHours, displayMinutes)}
                    {/* The foreman's own submit-generated presence: any manual
                        mark outranks it in the merge, so the director should
                        see it is a default, not a person's judgement. */}
                    {mark.is_auto && (
                        <span className="rounded bg-surface-raised px-1 text-[10px] font-semibold text-ink-subtle">
                            Авто
                        </span>
                    )}
                    {/* The shift is still a draft: the number can change with
                        the foreman's next autosave. */}
                    {mark.is_preliminary && (
                        <span className="rounded bg-accent/10 px-1 text-[10px] font-semibold text-accent-text">
                            Попередньо
                        </span>
                    )}
                </span>
            ),
            marker: mark.foreman,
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
                    <input
                        type="date"
                        value={attDate}
                        onChange={(e) => setAttDate(e.target.value)}
                        className="px-4 py-3 rounded-lg bg-surface-raised/50 text-ink border border-line-strong outline-none focus:border-accent text-sm font-semibold transition-colors shadow-sm"
                    />
                    <select
                        value={selectedSpec}
                        onChange={(e) => setSelectedSpec(e.target.value)}
                        className="px-4 py-3 rounded-lg bg-surface-raised/50 text-ink border border-line-strong outline-none focus:border-accent text-sm font-semibold transition-colors appearance-none cursor-pointer shadow-sm"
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
                        placeholder="Пошук (Ім'я, ID)..."
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        className="flex-1 min-w-[200px] px-4 py-3 rounded-lg bg-surface-raised/50 text-ink border border-line-strong outline-none focus:border-accent text-sm font-semibold transition-colors shadow-sm"
                    />
                </div>
            </div>

            <div className="mb-6 flex flex-wrap gap-2">
                <button
                    onClick={() => setActiveAbsenceFilter(null)}
                    aria-pressed={activeAbsenceFilter === null}
                    className={`rounded-full border px-3 py-1 text-sm font-semibold transition-colors duration-100 ${activeAbsenceFilter === null ? 'border-line-strong bg-surface-hover text-ink' : 'border-transparent text-ink-muted hover:bg-surface-hover hover:text-ink'}`}
                >
                    Всі відсутні
                </button>
                {ABSENCE_FILTERS.map((f) => (
                    <button
                        key={f.id}
                        onClick={() => setActiveAbsenceFilter(f.id)}
                        aria-pressed={activeAbsenceFilter === f.id}
                        className={`rounded-full border px-3 py-1 text-sm font-semibold transition-colors duration-100 ${activeAbsenceFilter === f.id ? `${f.bg} ${f.color} ${f.border}` : 'border-transparent text-ink-muted hover:bg-surface-hover hover:text-ink'}`}
                    >
                        {f.label}
                    </button>
                ))}
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                {filteredActiveWorkers.length === 0 ? (
                    <div className="col-span-full text-ink-subtle text-center p-10 font-semibold text-sm">
                        Співробітників не знайдено
                    </div>
                ) : (
                    filteredActiveWorkers.map((w, index) => {
                        const { badge, marker } = getAttendanceStatus(w.id);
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
                                        ? { animationDelay: `${Math.min(index, 8) * 25}ms` }
                                        : undefined
                                }
                                // The Card-interactive treatment, kept on a real
                                // <button> so the card stays keyboard-reachable.
                                className={`${entrance ? 'stagger-item ' : ''}flex cursor-pointer flex-col rounded-lg border bg-surface p-5 text-left transition-[border-color,transform,box-shadow] duration-100 ease-swift hover:-translate-y-px hover:shadow-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${hasConflict ? 'border-danger/30' : 'border-line hover:border-line-strong'}`}
                            >
                                <span className="mb-5 flex w-full items-start justify-between gap-3">
                                    <span className="truncate text-sm font-semibold leading-tight text-ink">
                                        {w.full_name}
                                        {hasConflict && (
                                            <span className="mt-2 flex items-center gap-1 text-xs text-danger">
                                                <AlertTriangle size={14} aria-hidden="true" />
                                                Конфлікт даних
                                            </span>
                                        )}
                                        {/* Level-1 stealth keeps the card in this grid but
                                            hides the person from «Статуси бригадирів» —
                                            without a cue the director can't tell why. */}
                                        {w.is_hidden_from_status && (
                                            <span className="mt-2 flex items-center gap-1 text-xs text-accent-text">
                                                <EyeOff size={14} aria-hidden="true" />
                                                Стелс 1
                                            </span>
                                        )}
                                    </span>
                                    <span className="shrink-0">{badge}</span>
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
                                </span>
                            </button>
                        );
                    })
                )}
            </div>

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
