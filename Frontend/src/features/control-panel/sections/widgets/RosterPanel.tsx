import { memo, useState, useMemo, useCallback, useEffect } from 'react';
import { AlertTriangle, EyeOff, Lock, MessageSquare, Users } from 'lucide-react';
import { Avatar, Button, Card, CardHeader, Switch } from '@/components/ui';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import ConflictBand from '@/features/control-panel/sections/widgets/ConflictBand';
import {
    ABSENCE_REASONS,
    ROSTER_STATE_FILTERS,
    formatTime,
    matchesStatusFilter,
    resolveAttendanceStatus,
    shortenName,
    type RosterStatusFilter,
} from '@/features/control-panel/sections/director.utils';
import { EMPLOYMENT_TINT, type EmploymentKind } from '@/lib/employment';
import { compareWorkers, normalizeRoleKey } from '@/lib/roles';
import { useSpecLabels } from '@/features/staff/useSpecLabels';
import { hasStarted } from '@/lib/date';
import type { LiveAttendanceRow } from '@/api/director.api';
import type { StaffMember } from '@/api/admin.api';

interface RosterPanelProps {
    workers: StaffMember[];
    liveAttendance: LiveAttendanceRow[];
    onSelectWorker: (worker: StaffMember) => void;
    /**
     * The day on screen, ISO. Only `starts_on` reads it, and it has to be the
     * VIEWED day rather than today: a hire who started on the 1st was not in
     * the crew on the 28th, and this card is opened on old dates all the time.
     */
    attDate: string;
    /**
     * Lifted to MainTab so the «На зміні» and «Відсутні» counters can drive it —
     * a counter has nothing to point at while the filter lives down here.
     */
    statusFilter: RosterStatusFilter;
    setStatusFilter: (filter: RosterStatusFilter) => void;
    /**
     * The payroll number of whoever is looking, so this board can leave them
     * out of it — see `activeWorkers`. `null` when the viewer is unknown, and
     * then nobody is hidden: a board short of one name is worse than a board
     * with one name too many.
     */
    viewerCode: string | null;
    /**
     * «Показати чернетки» — see useDirectorData.
     *
     * It lives in this header because it changes THIS list: with it off, a
     * brigade that has not pressed «Зберегти зміну» is simply not here. It used
     * to sit in a card of its own next to the date, where it read as a global
     * setting and answered a question nobody was asking at that point on the
     * screen (owner, 27.08.2026).
     */
    showDrafts: boolean;
    setShowDrafts: (show: boolean) => void;
    /**
     * «Підсвічувати оформлення» from the viewer's own settings, read by MainTab
     * and handed down.
     *
     * A prop rather than a hook call here, for the same reason the card below
     * takes one: this component renders fifty memoized children off it, and it
     * is the same answer for all of them. It also keeps the panel free of
     * queries, which is what lets its tests render it bare.
     *
     * Only the wash is gated. The «Оформлення» filter stays whatever this says
     * — reading the board plainly and asking who is unofficial are two
     * different needs, and the owner asked to stop seeing the colours, not to
     * stop being able to ask.
     */
    showTint: boolean;
}

/* Entrance stagger runs 200 ms delay (item 8) + 200 ms animation; the guard
   flips after both so removing .stagger-item is visually inert. */
const ENTRANCE_MS = 500;

/* Status chips are dot + label (icons.md): the dot carries the tone token. */
const noMarkChip = (
    <span className="flex items-center gap-1.5 text-xs font-semibold text-ink-subtle">
        <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-line-strong" />
        Не починав
    </span>
);

/* «Не починав» is a statement about a shift, and management does not work one
   in the sense this board means: nobody marks them, and that is not news. Same
   neutral tone, accurate wording. */
const noMarkNeededChip = (
    <span className="flex items-center gap-1.5 text-xs font-semibold text-ink-subtle">
        <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-line-strong" />
        Не потребує відмітки
    </span>
);

/* The shift is still a draft, so «Показати чернетки» must be on: the number can
   change with the foreman's next autosave and is not his final word. */
const preliminaryChip = (
    <span className="rounded bg-accent/10 px-1 text-[10px] font-semibold text-accent-text">
        Попередньо
    </span>
);

/* «2026-08-20» → «20.08.2026». The API speaks ISO; a director does not. */
function formatIsoDay(iso: string): string {
    const [y, m, d] = iso.split('-');
    return y && m && d ? `${d}.${m}.${y}` : iso;
}

/**
 * The chip on a worker card. What the status *is* comes from
 * resolveAttendanceStatus (shared with the HR calendar); this only paints it.
 *
 * Module scope, not a closure over the panel: WorkerCard below is memoized, and
 * a helper rebuilt on every render of the parent would be a new prop every time
 * — which is exactly the memo defeat this refactor exists to avoid.
 */
function renderAttendanceStatus(record: LiveAttendanceRow | undefined, isManagement = false) {
    const status = resolveAttendanceStatus(record);
    const { commentTip } = status;

    if (status.kind === 'unmarked') {
        return { badge: isManagement ? noMarkNeededChip : noMarkChip, marker: null, commentTip };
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
                {/* The foreman's own submit-generated presence: any manual mark
                    outranks it in the merge, so the director should see it is a
                    default, not a person's judgement. */}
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
}

interface WorkerCardProps {
    worker: StaffMember;
    /** This worker's row from the live board, or undefined if nobody marked him. */
    record: LiveAttendanceRow | undefined;
    onSelect: (worker: StaffMember) => void;
    /** null once the entrance has run; see ENTRANCE_MS. */
    staggerDelayMs: number | null;
    /**
     * «Підсвічувати оформлення» from this account's own settings.
     *
     * A prop and not a hook call, because the card is memoized: a hook here
     * would subscribe fifty cards to one query, and the value is the same for
     * all of them. It is stable across an unrelated dashboard push, like every
     * other prop on this component.
     */
    showTint: boolean;
    /**
     * The post as a person reads it, already resolved by the panel.
     *
     * A string and not the `useSpecLabels` function, for the same reason
     * `showTint` is a boolean and not a hook call: this card is memoized and
     * fifty of them render off one dictionary. A string prop compares by value,
     * so a card whose post did not move does not re-render when the dictionary
     * finally lands.
     */
    specLabel: string;
}

/**
 * One person in «Персонал та явка».
 *
 * Memoized, and that is the whole point of this component existing. The roster
 * used to be window-virtualized so that a dashboard push would not re-render the
 * entire factory — but the cost being paid there was the re-render, not the DOM
 * size, and the virtualizer bought it at the price of a scroll offset that had
 * to stay correct or the list rendered five rows into an empty band (twice
 * fixed, twice still wrong). At 50 workers the DOM is free; the re-render is
 * what memo removes, and it removes it without arithmetic.
 *
 * Props are deliberately all stable across an unrelated push: `record` is the
 * row object React Query hands back unchanged when that worker did not move,
 * and `onSelect` takes the worker so the parent can pass one callback to all.
 */
const WorkerCard = memo(function WorkerCard({
    worker,
    record,
    onSelect,
    staggerDelayMs,
    showTint,
    specLabel,
}: WorkerCardProps) {
    const { badge, marker, commentTip } = renderAttendanceStatus(record, worker.is_management);
    const hasConflict = record?.has_conflict || false;
    // The director has settled this day by hand; the merge stops looking for
    // the smallest figure here, and no tablet may overwrite it.
    const isLocked = record?.is_locked || false;

    return (
        // <button>, not <div onClick>: the card opens the worker's profile, so
        // it is an action, not text. It used to be unreachable from the keyboard,
        // and a screen reader did not announce that it could be pressed at all.
        <button
            type="button"
            onClick={() => onSelect(worker)}
            aria-label={`Відкрити досьє: ${worker.full_name}`}
            style={staggerDelayMs === null ? undefined : { animationDelay: `${staggerDelayMs}ms` }}
            // The Card-interactive treatment, kept on a real <button> so the
            // card stays keyboard-reachable. `relative isolate overflow-hidden`
            // is what lets the employment wash live behind the content as a
            // `-z-10` layer — see EMPLOYMENT_TINT in director.utils.
            className={`${staggerDelayMs === null ? '' : 'stagger-item '}relative isolate flex cursor-pointer flex-col overflow-hidden rounded-lg border bg-surface p-4 text-left transition-[border-color,transform,box-shadow] duration-100 ease-swift hover:-translate-y-px hover:shadow-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${hasConflict ? 'border-danger/30' : 'border-line hover:border-line-strong'}`}
        >
            {showTint && worker.employment_kind && (
                <span
                    aria-hidden="true"
                    className={`pointer-events-none absolute inset-0 -z-10 ${EMPLOYMENT_TINT[worker.employment_kind]}`}
                />
            )}
            {/* The badge takes its own line at every width. It used to sit
                beside the name from `sm` up, but `sm` measures the viewport
                while the card lives in a grid: at 1280px the grid is three
                columns, the card is narrower than a phone, and every name in
                the plant read «Керівн…» again (1280px pass, batch «Г6»). */}
            <span className="mb-3 flex w-full flex-col gap-2">
                {/* The two markers below used to live INSIDE the truncating span,
                    which carries white-space:nowrap and overflow:hidden — so
                    «Конфлікт даних» was clipped by the very rule meant for the
                    name. Truncation now applies to the name alone. */}
                <span className="flex min-w-0 items-start gap-2">
                    {/* The card is itself the button that opens the dossier, so
                        no `fullSrc`: a nested button is markup the keyboard
                        cannot resolve. The big version is one click away. */}
                    <Avatar
                        name={worker.full_name}
                        src={workerPhotoUrl(worker.id, 'thumb', worker.photo_version)}
                        size="sm"
                    />
                    <span className="flex min-w-0 flex-col gap-2">
                        <span className="truncate text-sm font-semibold leading-tight text-ink">
                            {worker.full_name}
                        </span>
                        {isLocked && (
                            <span className="flex items-center gap-1 text-xs text-accent-text">
                                <Lock size={14} aria-hidden="true" className="shrink-0" />
                                Закріплено
                            </span>
                        )}
                        {hasConflict && (
                            <span className="flex items-center gap-1 text-xs text-danger">
                                <AlertTriangle size={14} aria-hidden="true" className="shrink-0" />
                                Конфлікт даних
                            </span>
                        )}
                        {/* Level-1 stealth keeps the card in this grid but hides the
                        person from «Статуси бригадирів» — without a cue the
                        director can't tell why. */}
                        {worker.is_hidden_from_status && (
                            <span className="flex items-center gap-1 text-xs text-accent-text">
                                <EyeOff size={14} aria-hidden="true" className="shrink-0" />
                                Стелс 1
                            </span>
                        )}
                    </span>
                </span>
                <span className="flex shrink-0 items-center gap-1.5 self-start">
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
            <span className="mt-auto flex w-full flex-col gap-1">
                <span className="truncate overline">{specLabel}</span>
                {/* Two counts of the day, each under its own word. They differ
                    all day by design — the label is printed before the battery
                    is built, the work is written up after it — and the roster
                    used to show neither, which sent the director to a second
                    screen to answer «а скільки він зробив». Owner decision,
                    22.08.2026: both, side by side. */}
                <span className="truncate text-xs text-ink-subtle">
                    Друк: <span className="text-ink tnum">{worker.today_total}</span>
                    {' · '}
                    Записано: <span className="text-ink tnum">{worker.today_output}</span>
                </span>
                {/* Drawn only when somebody marked him. This line used to be
                    reserved at every card with `invisible`, to keep the footers
                    of a row level — but `mt-auto` above already does that, and
                    the reservation cost every card in the plant a blank line of
                    height it never used (batch «Д10»). */}
                {marker && (
                    <span className="truncate text-xs text-ink-subtle">
                        Відмітив: <span className="text-ink">{shortenName(marker)}</span>
                    </span>
                )}
                {/* The note itself, not only an icon: the card is the director's
                    first glance, and a note exists to be read. */}
                {commentTip && (
                    <span className="whitespace-pre-line text-xs text-accent-text">
                        {commentTip}
                    </span>
                )}
            </span>
        </button>
    );
});

/** The «Персонал та Явка» card: filters, worker cards, and the stealth section. */
export default function RosterPanel({
    workers,
    liveAttendance,
    onSelectWorker,
    attDate,
    statusFilter,
    setStatusFilter,
    viewerCode,
    showDrafts,
    setShowDrafts,
    showTint,
}: RosterPanelProps) {
    const [searchQuery, setSearchQuery] = useState('');
    const [selectedSpec, setSelectedSpec] = useState<string>('');
    const [employmentFilter, setEmploymentFilter] = useState<'' | EmploymentKind>('');
    // The roster payload carries the stored code only. Since «Е5» that code is
    // an English slug for every post the director typed, so the dictionary is
    // what turns `motalnyk` back into «Мотальник» — here, in the filter
    // dropdown, and in the stealth section below.
    const specLabel = useSpecLabels();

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
            // Undefined and null are the same answer here — «not known» — and
            // neither passes a filter that asks for one of the three kinds.
            if (employmentFilter) res = res.filter((w) => w.employment_kind === employmentFilter);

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
        [searchQuery, selectedSpec, employmentFilter, statusFilter, attendanceById],
    );

    // A hire entered before their first day is nobody's to mark yet — the
    // backend keeps them out of get_allowed_workers, so a card here would be a
    // card that answers 403. They are visible in HR's «Штат», which is where
    // somebody entered them.
    const activeWorkers = useMemo(
        () =>
            workers.filter(
                (w) =>
                    !w.is_hidden &&
                    // The order partner («У-1») is not staff: nobody marks
                    // him, and «Не потребує відмітки» would say he works here.
                    !w.is_external &&
                    hasStarted(w.starts_on, attDate) &&
                    // Nobody ticks themselves in. A foreman's presence is
                    // written when he submits the shift, and nobody marks
                    // management at all — so a card for the viewer is a card
                    // with nothing to do on it. The dossier switch is the
                    // exception, and the rule reads THE SWITCH, never the
                    // attendance: a row that appeared or vanished when
                    // somebody was marked would be the very fault this batch
                    // is about.
                    (Boolean(w.can_mark_self) || w.unique_code !== viewerCode),
            ),
        [workers, attDate, viewerCode],
    );

    // compareWorkers, not a local rule: this panel used to lead with conflicts
    // and then with the undecided, so a card moved twice while the director was
    // still reading it. A conflict keeps its red border and its «Конфлікт»
    // marker, and the counters above still filter to it — what it lost is the
    // power to reorder the grid under somebody's hand.
    const filteredActiveWorkers = useMemo(
        () => filterWorkerList(activeWorkers).sort(compareWorkers),
        [activeWorkers, filterWorkerList],
    );

    /**
     * Is anything currently keeping people out of the grid?
     *
     * Three rewrites of this card chased a rendering fault that was not there,
     * because nothing on screen ever distinguished «половина не показується»
     * from «половина відфільтрована» (owner report, 19.08.2026). The header
     * below states both numbers, and this flag turns on the way back.
     *
     * `statusFilter` deserves the suspicion most: it is set from the counters
     * ABOVE this card (MainTab.focusRoster), so the director can end up in a
     * narrowed roster without having touched a filter at all.
     */
    const isNarrowed =
        Boolean(searchQuery) ||
        Boolean(selectedSpec) ||
        Boolean(employmentFilter) ||
        statusFilter !== 'all';

    const resetFilters = useCallback(() => {
        setSearchQuery('');
        setSelectedSpec('');
        setEmploymentFilter('');
        setStatusFilter('all');
    }, [setStatusFilter]);
    const filteredStealthWorkers = useMemo(
        () => filterWorkerList(stealthWorkers).sort(compareWorkers),
        [stealthWorkers, filterWorkerList],
    );

    const uniqueSpecsRaw = useMemo(
        () =>
            Array.from(
                new Set(workers.map((w) => normalizeRoleKey(w.specialization)).filter(Boolean)),
            ),
        [workers],
    );

    /**
     * Is the «Оформлення» filter worth a control at all?
     *
     * The column reaches only holders of `export_salary` — a foreman's roster
     * never carries it — and until HR has answered the question for somebody
     * it is null for the whole plant. A dropdown that can only ever return an
     * empty grid is not a filter, so it is not drawn.
     */
    const employmentKnown = useMemo(() => workers.some((w) => w.employment_kind), [workers]);

    // Who set a stealth. The server ships the author as an id precisely so it
    // does not have to join for a name the client is already holding.
    const nameById = useMemo(() => new Map(workers.map((w) => [w.id, w.full_name])), [workers]);

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Users size={16} aria-hidden="true" />
                        Персонал та явка
                    </span>
                }
                subtitle={
                    <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                        <span>
                            Показано {filteredActiveWorkers.length} з {activeWorkers.length}
                        </span>
                        {stealthWorkers.length > 0 && (
                            <span className="text-accent-text">
                                · {stealthWorkers.length} у стелс-відділі нижче
                            </span>
                        )}
                        {isNarrowed && <span className="text-warning">· фільтр увімкнено</span>}
                    </span>
                }
                action={
                    <div className="flex flex-wrap items-center justify-end gap-3">
                        <Switch
                            checked={showDrafts}
                            onChange={setShowDrafts}
                            label="Показати чернетки"
                            description="Явка бригад, які ще не натиснули «Зберегти зміну»"
                            className="sm:max-w-[320px]"
                        />
                        {isNarrowed && (
                            <Button variant="secondary" size="sm" onClick={resetFilters}>
                                Показати всіх
                            </Button>
                        )}
                    </div>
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
                                {specLabel(s)}
                            </option>
                        ))}
                    </select>
                    {employmentKnown && (
                        <select
                            aria-label="Оформлення"
                            value={employmentFilter}
                            onChange={(e) =>
                                setEmploymentFilter(e.target.value as '' | EmploymentKind)
                            }
                            className="min-w-0 max-w-full px-4 py-3 rounded-lg bg-surface-raised/50 text-ink border border-line-strong outline-none focus:border-accent text-sm font-semibold transition-colors appearance-none cursor-pointer shadow-sm"
                        >
                            <option value="">Будь-яке оформлення</option>
                            <option value="official">Офіційно</option>
                            <option value="unofficial">Неофіційно</option>
                            <option value="trainee">Стажер</option>
                        </select>
                    )}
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
                        // The active chip used to differ by a background shade
                        // alone, which on an office monitor reads as «no filter
                        // is on» — and this one is set by clicking a counter
                        // above the card, not by choosing it here.
                        className={`inline-flex min-h-11 items-center rounded-full border px-3 py-1 text-sm font-semibold transition-colors duration-100 md:min-h-0 ${statusFilter === f.id ? 'border-accent bg-accent/15 text-accent-text' : 'border-transparent text-ink-muted hover:bg-surface-hover hover:text-ink'}`}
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
                        className={`inline-flex min-h-11 items-center rounded-full border px-3 py-1 text-sm font-semibold transition-colors duration-100 md:min-h-0 ${statusFilter === f.id ? `${f.bg} ${f.color} ${f.border}` : 'border-transparent text-ink-muted hover:bg-surface-hover hover:text-ink'}`}
                    >
                        {f.label}
                    </button>
                ))}
            </div>

            {/* Above the grid, and read from the whole board rather than from
                what the chips above left — see ConflictBand. */}
            <ConflictBand
                liveAttendance={liveAttendance}
                onSelect={(workerId) => {
                    const person = workers.find((w) => w.id === workerId);
                    if (person) onSelectWorker(person);
                }}
            />

            {filteredActiveWorkers.length === 0 ? (
                <div className="text-ink-subtle text-center p-10 font-semibold text-sm">
                    Співробітників не знайдено
                </div>
            ) : (
                /* A plain grid, deliberately. This list was window-virtualized
                   until the empty band under the twelfth card was traced to it:
                   when the viewport does not overlap the measured span the
                   library's range collapses to index 0 and renders `overscan`
                   rows into a container sized for all of them. Two attempts at
                   keeping the offset honest did not settle it. The factory is
                   fifty people — seventeen rows — so there is nothing here worth
                   virtualizing, and the re-render cost that justified it is paid
                   by memo on the card instead. Revisit past ~300 workers;
                   useWindowListOffset and useVirtualScaleReset are still in the
                   tree and still correct. */
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
                    {filteredActiveWorkers.map((w, index) => (
                        <WorkerCard
                            key={w.id}
                            worker={w}
                            record={attendanceById.get(w.id)}
                            onSelect={onSelectWorker}
                            staggerDelayMs={entrance ? Math.min(index, 8) * 25 : null}
                            showTint={showTint}
                            specLabel={specLabel(w.specialization)}
                        />
                    ))}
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
                            const record = attendanceById.get(w.id);
                            const { badge } = renderAttendanceStatus(record, w.is_management);
                            const hasConflict = record?.has_conflict || false;

                            return (
                                <button
                                    key={w.id}
                                    type="button"
                                    onClick={() => onSelectWorker(w)}
                                    aria-label={`Відкрити досьє: ${w.full_name}`}
                                    className={`relative isolate flex cursor-pointer flex-col overflow-hidden rounded-lg border bg-surface p-4 text-left transition-[border-color,transform,box-shadow] duration-100 ease-swift hover:-translate-y-px hover:shadow-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${hasConflict ? 'border-danger/30' : 'border-accent/40 hover:border-accent'}`}
                                >
                                    {showTint && w.employment_kind && (
                                        <span
                                            aria-hidden="true"
                                            className={`pointer-events-none absolute inset-0 -z-10 ${EMPLOYMENT_TINT[w.employment_kind]}`}
                                        />
                                    )}
                                    {/* Badge on its own line at every width, like the
                                        ordinary card above — the card sits in the same
                                        three-column grid. */}
                                    <span className="mb-3 flex w-full flex-col gap-2">
                                        <span className="flex min-w-0 items-start gap-2">
                                            <Avatar
                                                name={w.full_name}
                                                src={workerPhotoUrl(w.id, 'thumb', w.photo_version)}
                                                size="sm"
                                            />
                                            {/* The marker used to sit INSIDE the
                                                truncating span, which carries
                                                white-space:nowrap and
                                                overflow:hidden — so «Конфлікт»
                                                was clipped by the rule written
                                                for the name. Same shape as the
                                                ordinary card above: truncation
                                                on the name alone. */}
                                            <span className="flex min-w-0 flex-1 flex-col gap-2">
                                                <span className="truncate text-sm font-semibold leading-tight text-accent-text">
                                                    {w.full_name}
                                                </span>
                                                {hasConflict && (
                                                    <span className="flex items-center gap-1 text-xs text-danger">
                                                        <AlertTriangle
                                                            size={14}
                                                            aria-hidden="true"
                                                            className="shrink-0"
                                                        />
                                                        Конфлікт
                                                    </span>
                                                )}
                                            </span>
                                        </span>
                                        <span className="shrink-0 self-start">{badge}</span>
                                    </span>
                                    <span className="mt-auto flex w-full flex-col gap-1">
                                        <span className="truncate overline">
                                            {specLabel(w.specialization)}
                                        </span>
                                        {/* Distinguish level 2 inside the stealth section:
                                            both is_hidden levels live here, but only 2
                                            stays on the «Статуси бригадирів» board. */}
                                        {w.show_in_status_when_hidden && (
                                            <span className="w-fit rounded-full bg-accent/15 px-2 py-0.5 text-xs font-semibold text-accent-text">
                                                Стелс 2 — видимий у статусах
                                            </span>
                                        )}
                                        {/* Why, by whom and until when. A hidden
                                            worker leaves no other trace of the
                                            decision — this card is where the
                                            director reads it back. */}
                                        {w.stealth_reason && (
                                            <span className="text-xs leading-snug text-ink-muted">
                                                {w.stealth_reason}
                                            </span>
                                        )}
                                        {(w.stealth_set_by_id || w.stealth_until) && (
                                            <span className="text-xs text-ink-subtle">
                                                {w.stealth_set_by_id
                                                    ? `Приховав: ${shortenName(nameById.get(w.stealth_set_by_id) ?? '—')}`
                                                    : ''}
                                                {w.stealth_set_by_id && w.stealth_until
                                                    ? ' · '
                                                    : ''}
                                                {w.stealth_until
                                                    ? `до ${formatIsoDay(w.stealth_until)}`
                                                    : ''}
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
