import { Fragment, useCallback, useState, useMemo } from 'react';
import {
    Archive,
    Check,
    Lock,
    MessageSquare,
    RotateCcw,
    Search,
    SlidersHorizontal,
} from 'lucide-react';
import type { OtherForemanComment, OtherForemanMark, WorkerInfo } from '@/types';
import type { ShiftDayRow } from '@/api/foreman.api';
import { getWorkerSpec, tradeGroupOf, type TradeGroup } from '@/lib/roles';
import { trialCount } from '@/lib/trialProgress';
import { useForemanStore } from '@/store/useForemanStore';
import { Avatar, Badge, Button, EmptyState, Input, Modal } from '@/components/ui';
import { workerPhotoUrl } from '@/api/workerPhotos.api';

import AdvancedFiltersModal from '@/TabletApp/components/modals/AdvancedFiltersModal';
import MyAttendanceBlock from '@/TabletApp/components/tabs/MyAttendanceBlock';
import OtherMarkLine from '@/TabletApp/components/tabs/OtherMarkLine';
import { differingMarks } from '@/TabletApp/components/tabs/otherMarks';
import ArchiveWorkerDialog from '@/features/staff/ArchiveWorkerDialog';
import { useCloseProfile, useOpenProfile } from '@/features/people/ProfileDrawerProvider';
import { useLendFooterAction } from '@/features/people/profileFooter';
import type { ArchiveChoice } from '@/lib/workerStatus';
import { useAttendanceVisibility } from '@/TabletApp/components/tabs/useAttendanceVisibility';
import {
    BatchPopup,
    SelectionBar,
    type BatchChoice,
    type BatchOutcome,
} from '@/TabletApp/components/tabs/AttendanceBatch';
import { forecastLine, outputLine, subLine } from '@/TabletApp/components/tabs/attendanceDay';
import {
    MACRO_CATS,
    chipBase,
    chipIdle,
    chipSelected,
} from '@/TabletApp/components/tabs/rosterFilters';

/**
 * Absence reasons and the chip each one paints.
 *
 * `chip` holds a COMPLETE class string, never an interpolated one. The old
 * code built the border from the text colour at render time —
 * `border-[${color.replace('text-','')}]` — which produced the invalid
 * `border-[[#60a5fa]]`, so the chips had no border at all. Tailwind also scans
 * source text at build time and never sees a class assembled at runtime, so
 * even a correct expression would have emitted nothing.
 */
/**
 * The trade chips over the list («Р-27» pass 2, S4): the work, said short, in
 * the order the picture draws them. The people's headings (`peopleLabel`)
 * stay with the post groups in «Всі фільтри».
 */
const TRADE_CHIPS: { key: TradeGroup['key']; label: string }[] = [
    { key: 'WELDERS', label: 'Зварка' },
    { key: 'SOLDERERS', label: 'Пайка' },
    { key: 'ASSEMBLERS', label: 'Збірка' },
];

const ABSENCE_CHIPS = [
    { id: 'sick', label: 'Лікарняний', chip: 'bg-info/15 text-info' },
    { id: 'vacation', label: 'Відпустка', chip: 'bg-success/15 text-success' },
    { id: 'personal', label: 'Відгул', chip: 'bg-accent/10 text-accent-text' },
    { id: 'truancy', label: 'Прогул', chip: 'bg-danger/15 text-danger' },
];

const MINUTE_OPTIONS = [
    { value: 0, label: '00' },
    { value: 15, label: '15' },
    { value: 30, label: '30' },
    { value: 45, label: '45' },
];

export interface AttendanceRecord {
    isPresent: boolean;
    hours: number | string; // A string is needed for when the user clears the input (an empty field)
    minutes: number;
    absence_reason: string | null;
    /** The foreman's note on the mark; kept in the cache so closing the shift replays it. */
    comment: string | null;
    /**
     * When the director locked this mark with «Перезаписати явку».
     *
     * Optional because the optimistic cache writer builds records from scratch
     * — a row this panel has just created cannot be locked by definition.
     */
    lockedAt?: string | null;
}

interface AttendanceTabProps {
    attendance: Record<number, AttendanceRecord>;
    /**
     * The person holding the tablet, when the roster contains them — that is,
     * when «Може відмічати себе» is on. Their day is answered in «Моя явка»
     * above the crew, never as a row inside it.
     */
    me: WorkerInfo | null;
    filteredWorkers: WorkerInfo[];
    /** How many the presence tab holds before the post filter and the search. */
    rosterInTab: number;
    /**
     * How many people each tab holds according to the attendance itself.
     *
     * Counted without the linger window on purpose: a row that has just been
     * marked is still drawn here for a moment, and the figures must not wait
     * for it. The number is right immediately, the row catches up.
     */
    tabCounts: { present: number; absent: number };
    /**
     * Rows marked within the last instant — highlighted where they stand,
     * before they move to the other tab (owner: «Вкладки оставить»).
     */
    justMarked: number[];
    availableSpecs: string[];
    /**
     * Which of `availableSpecs` are management, decided by the backend's
     * `is_management` on the people holding them rather than by a list here.
     */
    managementSpecs: Set<string>;
    /**
     * The server's trade of each post («Л-2a»), read off the people wearing
     * it. Optional so the read-only views and the older tests keep rendering;
     * absent, the chips fall back to the post lists of `lib/roles`.
     */
    tradeOfSpec?: ReadonlyMap<string, string> | undefined;
    /** Notes other foremen left today — read-only in the comment modal. */
    othersComments: OtherForemanComment[];
    /**
     * What the other foremen of the date handed in («Р-23»). Optional so the
     * read-only views and the older tests keep rendering; absent draws no line.
     */
    othersMarks?: OtherForemanMark[] | undefined;
    /** «Повідомити про розбіжність»; absent means the line has no button. */
    notifyConflict?: ((workerId: number) => Promise<string>) | undefined;
    toggleAttendance: (workerId: number) => void;
    /**
     * «Зняти відмітку» — back to «Не відмічено», not to «Відсутній» («Р-5»).
     *
     * Optional so the read-only shift view and the tests that render this tab
     * without the dashboard behind it keep working; the button is drawn only
     * when it is passed.
     */
    clearAttendance?: ((workerId: number) => void) | undefined;
    /** «Скинути явку» («Р-6»); absent means the button is not drawn. */
    markEverybodyPresent?: (() => void) | undefined;
    handleHoursChange: (workerId: number, value: string) => void;
    handleHoursBlur: (workerId: number) => void;
    handleMinutesChange: (workerId: number, value: number) => void;
    /** «Ш-3»: the archive, with a reason — a person is never deleted. */
    archiveWorker: (workerId: number, reason: ArchiveChoice) => void;
    onRequireAbsenceReason?: (worker: WorkerInfo) => void;
    onSaveComment: (workerId: number, text: string) => void;
    /**
     * The day under each name («Р-27» pass 2): output, forecast, table, mark.
     * Optional so the read-only views and the older tests keep rendering;
     * absent, the row draws the name and the post only.
     */
    dayByWorker?: ReadonlyMap<number, ShiftDayRow> | undefined;
    /** «Застосувати до N людей»; absent means no row carries a checkbox. */
    applyToMany?: ((ids: number[], choice: BatchChoice) => Promise<BatchOutcome>) | undefined;
}

/**
 * «Архівувати» in the person card's footer, lent by «Явка» («Р-27» pass 3).
 *
 * The tablet's own card (`WorkerInfoModal`) carried this act and the drawer
 * replaced that card, so the act moved with it: «Ш-3», the archive with its
 * reason, is the one way off the crew, and a foreman stands here when somebody
 * stops coming in. The card closes once the archive is asked for — the person
 * is leaving the list it was opened from.
 */
function ArchiveFromCard({
    worker,
    onArchive,
}: {
    worker: WorkerInfo;
    onArchive: (id: number, reason: ArchiveChoice) => void;
}) {
    const [asking, setAsking] = useState(false);
    const closeCard = useCloseProfile();
    return (
        <>
            {/* Quiet and danger-outlined: it takes a person off the crew,
                so it never looks like the card's own next step. */}
            <button
                type="button"
                onClick={() => setAsking(true)}
                className="inline-flex min-h-11 items-center justify-center gap-1.5 rounded-md border border-danger/40 bg-transparent px-3 text-sm font-semibold whitespace-nowrap text-danger hover:border-danger focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-danger md:min-h-10"
            >
                <Archive size={16} aria-hidden="true" />
                Архівувати
            </button>
            {asking && (
                <ArchiveWorkerDialog
                    fullName={worker.full_name}
                    message={
                        `Зникне зі списку явки. Табельний номер ${worker.unique_code} ` +
                        'лишається закріпленим за карткою назавжди — нікому іншому його не ' +
                        'видати. Явка, виробіток і журнал друку залишаються у звітах. ' +
                        'Повернути може «Директор».'
                    }
                    onCancel={() => setAsking(false)}
                    onConfirm={(reason) => {
                        setAsking(false);
                        onArchive(worker.id, reason);
                        closeCard();
                    }}
                />
            )}
        </>
    );
}

export default function AttendanceTab({
    attendance,
    me,
    filteredWorkers,
    rosterInTab,
    tabCounts,
    justMarked,
    availableSpecs,
    managementSpecs,
    tradeOfSpec,
    othersComments,
    othersMarks,
    notifyConflict,
    toggleAttendance,
    clearAttendance,
    markEverybodyPresent,
    handleHoursChange,
    handleHoursBlur,
    handleMinutesChange,
    archiveWorker,
    onRequireAbsenceReason,
    onSaveComment,
    dayByWorker,
    applyToMany,
}: AttendanceTabProps) {
    const {
        activeFilters,
        toggleFilter,
        setFiltersBatch,
        clearRosterFilters,
        searchQuery,
        setSearchQuery,
    } = useForemanStore();
    // «Р-27» pass 3: a row opens the person card in the drawer, and the
    // drawer's footer carries «Архівувати» while this screen is open.
    const openProfile = useOpenProfile();
    const lendArchive = useCallback(
        (id: number) => {
            const worker = filteredWorkers.find((w) => w.id === id);
            return worker ? <ArchiveFromCard worker={worker} onArchive={archiveWorker} /> : null;
        },
        [filteredWorkers, archiveWorker],
    );
    useLendFooterAction(lendArchive);
    // The two «Статус» switches read from the same store, but the choice
    // belongs to the account rather than to the tablet («К-N11») — the hook
    // seeds them from the session check and writes every tap back.
    const { showPresent, showAbsent, setShowPresent, setShowAbsent } = useAttendanceVisibility();
    const [showAdvancedFilters, setShowAdvancedFilters] = useState(false);
    // The comment modal: which worker's note is open, and the draft text.
    const [commentWorker, setCommentWorker] = useState<WorkerInfo | null>(null);
    const [commentDraft, setCommentDraft] = useState('');
    // «Р-27» pass 2: the ticked rows, the popup over them, and the one filter
    // chip that is this screen's own rather than the account's.
    const [selected, setSelected] = useState<ReadonlySet<number>>(new Set());
    const [batchOpen, setBatchOpen] = useState(false);
    const [onlyUnmarked, setOnlyUnmarked] = useState(false);
    const [trade, setTrade] = useState<TradeGroup['key'] | null>(null);

    const othersByWorker = useMemo(() => {
        const map: Record<number, OtherForemanComment[]> = {};
        othersComments.forEach((c) => {
            (map[c.worker_id] ??= []).push(c);
        });
        return map;
    }, [othersComments]);

    const marksByWorker = useMemo(() => {
        const map: Record<number, OtherForemanMark[]> = {};
        (othersMarks ?? []).forEach((m) => {
            (map[m.worker_id] ??= []).push(m);
        });
        return map;
    }, [othersMarks]);

    const openCommentModal = (worker: WorkerInfo) => {
        setCommentDraft(attendance[worker.id]?.comment ?? '');
        setCommentWorker(worker);
    };

    const saveCommentAndClose = () => {
        if (commentWorker) onSaveComment(commentWorker.id, commentDraft);
        setCommentWorker(null);
    };

    const categorySpecs = useMemo(() => {
        const cats: Record<string, string[]> = {};
        MACRO_CATS.forEach((cat) => {
            cats[cat.key] = [];
        });
        availableSpecs.forEach((spec: string) => {
            // Management first: a director who is also on a trade post is on
            // this screen as management, which is how the plant reads them.
            const key = managementSpecs.has(spec)
                ? 'MANAGEMENT'
                : (tradeGroupOf(spec, tradeOfSpec?.get(spec))?.key ?? 'WORKERS');
            cats[key]?.push(spec);
        });
        return cats;
    }, [availableSpecs, managementSpecs, tradeOfSpec]);

    // activeFilters blocks rather than admits (see useForemanStore), so a
    // category counts as on while any of its posts is not explicitly hidden.
    const isCategoryActive = (catKey: string) => {
        const specs = categorySpecs[catKey];
        if (!specs || specs.length === 0) return false;
        return specs.some((s) => activeFilters[s] !== false);
    };

    const toggleCategory = (catKey: string) => {
        const specs = categorySpecs[catKey];
        if (!specs || specs.length === 0) return;
        const currentlyActive = isCategoryActive(catKey);
        const updates: Record<string, boolean> = {};
        specs.forEach((s) => {
            updates[s] = !currentlyActive;
        });
        setFiltersBatch(updates);
    };

    // The post filter or the search box is holding somebody back.
    const filtersNarrow = filteredWorkers.length < rosterInTab;

    // The two presence switches used to be left out of this line, because they
    // were on screen beside the list and what they were set to was plain to
    // see. Below `md` the rail they live in is hidden and they are in the
    // sheet, so an off switch is now exactly what a hidden post filter always
    // was - a roster shortened from somewhere the foreman cannot see. It is
    // named here, and the button beside it is the way back («Л-3»).
    const narrowing: string[] = [];
    if (filtersNarrow) narrowing.push('увімкнено фільтр');
    if (!showPresent) narrowing.push('список «Присутні» вимкнено');
    if (!showAbsent) narrowing.push('список «Відсутні» вимкнено');
    const isNarrowed = narrowing.length > 0;

    /**
     * Everything that can quietly shorten the roster, undone in one tap.
     *
     * The two switches go through the hook rather than the store: since
     * «К-N11» they belong to the account, so turning them back on has to reach
     * the server the same way tapping them does.
     *
     * It lives in the «Всі фільтри» sheet since «Р-4» (owner, 20.09.2026). The
     * button used to sit on the list beside the «Показано N з M» line, where it
     * cost a row of the densest screen a foreman touches to say something the
     * counter line already says. The line still names every narrowing; the way
     * back is one tap further in, next to the controls that did the narrowing.
     */
    const resetFilters = () => {
        clearRosterFilters();
        if (!showPresent) setShowPresent(true);
        if (!showAbsent) setShowAbsent(true);
    };

    // What the «Всі фільтри» badge counts below `md`: groups switched fully
    // off, plus each list switched off. Groups and not posts - a chip writes
    // every post of its group at once, so counting posts would read «11» for
    // one tap on «Паяльники».
    const hiddenFilters =
        MACRO_CATS.filter(
            (cat) => (categorySpecs[cat.key]?.length ?? 0) > 0 && !isCategoryActive(cat.key),
        ).length +
        (showPresent ? 0 : 1) +
        (showAbsent ? 0 : 1);

    // An empty list means one of four different things, and each one has a
    // different next step: both lists are switched off, a filter is holding
    // people back, everybody is on the list that is off, or nobody has been
    // registered at all. One line — «Співробітників не знайдено» — was said to
    // all of them and answered none (C-15).
    const bothOff = !showPresent && !showAbsent;
    const rosterTotal = tabCounts.present + tabCounts.absent;
    const onTheOtherList = showPresent ? tabCounts.absent : tabCounts.present;

    // The summary line and the «Без відмітки» chip count what is on screen
    // before that chip narrows it: management needs no mark (owner, 22.08.2026).
    const needsMark = (w: WorkerInfo) => !attendance[w.id] && !w.is_management;
    const markedCount = filteredWorkers.filter((w) => attendance[w.id]).length;
    const pendingCount = filteredWorkers.filter(needsMark).length;
    const absentCount = filteredWorkers.filter((w) => attendance[w.id]?.isPresent === false).length;
    // The trade a row counts under: the server's `trade_group` first («Л-2a»),
    // management under none — a director on a trade post is management here.
    const tradeOf = (w: WorkerInfo) =>
        w.is_management ? null : (tradeGroupOf(w.specialization, w.trade_group)?.key ?? null);
    const inTrade = (key: TradeGroup['key']) =>
        filteredWorkers.filter((w) => tradeOf(w) === key).length;
    const tradeChips = TRADE_CHIPS.filter((chip) => inTrade(chip.key) > 0);
    const shownWorkers = filteredWorkers.filter(
        (w) => (trade === null || tradeOf(w) === trade) && (!onlyUnmarked || needsMark(w)),
    );
    // «Показано N з M» only while something on this screen is narrowing it.
    const screenNarrows = isNarrowed || onlyUnmarked || trade !== null;

    const toggleSelected = (workerId: number) =>
        setSelected((prev) => {
            const next = new Set(prev);
            if (next.has(workerId)) next.delete(workerId);
            else next.add(workerId);
            return next;
        });
    // Names, in roster order, of everybody ticked who is still on screen. A
    // name filtered away is dropped from the batch rather than changed unseen.
    const selectedWorkers = filteredWorkers.filter((w) => selected.has(w.id));

    return (
        <div className="w-full flex flex-col gap-4 animate-fade-in">
            <AdvancedFiltersModal
                isOpen={showAdvancedFilters}
                onClose={() => setShowAdvancedFilters(false)}
                availableSpecs={availableSpecs}
                activeFilters={activeFilters}
                toggleFilter={toggleFilter}
                showPresent={showPresent}
                showAbsent={showAbsent}
                setShowPresent={setShowPresent}
                setShowAbsent={setShowAbsent}
                presentCount={tabCounts.present}
                absentCount={tabCounts.absent}
                categorySpecs={categorySpecs}
                isCategoryActive={isCategoryActive}
                toggleCategory={toggleCategory}
                resetFilters={isNarrowed ? resetFilters : undefined}
            />

            {/* COMMENT MODAL — the foreman's own note plus, read-only, what
                other foremen wrote about the same person today. */}
            {commentWorker && (
                <Modal
                    isOpen
                    onClose={() => setCommentWorker(null)}
                    size="sm"
                    title={`Коментар: ${commentWorker.full_name}`}
                    footer={
                        attendance[commentWorker.id] ? (
                            <div className="flex w-full gap-3">
                                <Button
                                    variant="secondary"
                                    className="flex-1"
                                    onClick={() => setCommentWorker(null)}
                                >
                                    Скасувати
                                </Button>
                                <Button
                                    variant="primary"
                                    className="flex-[2]"
                                    onClick={saveCommentAndClose}
                                >
                                    Зберегти коментар
                                </Button>
                            </div>
                        ) : undefined
                    }
                >
                    {attendance[commentWorker.id] ? (
                        <textarea
                            aria-label="Текст коментаря"
                            className="w-full h-[100px] resize-none rounded-md border border-line bg-surface-raised p-3 text-base text-ink outline-none focus:border-accent"
                            placeholder="Наприклад: запізнився на годину…"
                            maxLength={500}
                            value={commentDraft}
                            onChange={(e) => setCommentDraft(e.target.value)}
                            autoFocus
                        />
                    ) : (
                        <p className="text-sm text-ink-muted font-semibold">
                            Спочатку відмітьте працівника — коментар додається до відмітки.
                        </p>
                    )}
                    {(othersByWorker[commentWorker.id] ?? []).length > 0 && (
                        <div className="mt-4 flex flex-col gap-2">
                            <span className="overline">Коментарі інших бригадирів</span>
                            {(othersByWorker[commentWorker.id] ?? []).map((c, i) => (
                                <div
                                    key={`${c.foreman_name}-${i}`}
                                    className="rounded-md bg-surface px-3 py-2 text-sm"
                                >
                                    <span className="font-semibold text-ink-muted">
                                        {c.foreman_name}:
                                    </span>{' '}
                                    {c.comment}
                                </div>
                            ))}
                        </div>
                    )}
                </Modal>
            )}

            {/* THE LIST, full width since «Р-27» pass 2: the filters that
                were a 240px rail are one strip of chips above it. */}
            <div className="flex min-w-0 w-full flex-col gap-3">
                {/* The reader's own day, above the search box: it must not be
                    reachable only by clearing a filter (owner, 27.08.2026). */}
                {me && (
                    <MyAttendanceBlock
                        me={me}
                        record={attendance[me.id]}
                        minuteOptions={MINUTE_OPTIONS}
                        toggleAttendance={toggleAttendance}
                        handleHoursChange={handleHoursChange}
                        handleHoursBlur={handleHoursBlur}
                        handleMinutesChange={handleMinutesChange}
                    />
                )}

                {/* SEARCH */}
                <div className="sticky top-0 z-10 bg-canvas pt-1 pb-3 lg:py-0 lg:static">
                    <div className="flex items-center gap-2">
                        <div className="relative min-w-0 flex-1">
                            <div className="pointer-events-none absolute inset-y-0 left-4 flex items-center">
                                <Search size={16} aria-hidden="true" className="text-ink-muted" />
                            </div>
                            <Input
                                aria-label="Пошук працівника"
                                aria-describedby="att-search-hint"
                                placeholder="Знайти людину"
                                value={searchQuery}
                                onChange={(e) => setSearchQuery(e.target.value)}
                                className="pl-11 sm:pr-48"
                            />
                            {/* What the box searches, said beside it rather
                                than as a placeholder that vanishes on the
                                first letter. */}
                            <span
                                id="att-search-hint"
                                className="pointer-events-none absolute inset-y-0 right-4 hidden items-center text-[13px] text-ink-subtle sm:flex"
                            >
                                імʼя, табельний №, стіл
                            </span>
                        </div>
                    </div>
                </div>

                {/* THE FILTER CHIPS («Р-27» pass 2): everybody, each trade on
                    the roster, the unmarked, and «Всі фільтри» — where the
                    presence switches («К-N11», the account's) and the post
                    groups live. Every count is what is on screen before these
                    chips narrow it. */}
                <div role="group" aria-label="Фільтр" className="flex flex-wrap items-center gap-2">
                    <button
                        type="button"
                        aria-pressed={trade === null && !onlyUnmarked}
                        onClick={() => {
                            setTrade(null);
                            setOnlyUnmarked(false);
                        }}
                        className={`${chipBase} gap-1.5 ${trade === null && !onlyUnmarked ? chipSelected : chipIdle}`}
                    >
                        Усі
                        <b aria-hidden="true" className="tnum font-extrabold">
                            {filteredWorkers.length}
                        </b>
                    </button>
                    {tradeChips.map((chip) => (
                        <button
                            key={chip.key}
                            type="button"
                            aria-pressed={trade === chip.key}
                            onClick={() => setTrade((on) => (on === chip.key ? null : chip.key))}
                            className={`${chipBase} gap-1.5 ${trade === chip.key ? chipSelected : chipIdle}`}
                        >
                            {chip.label}
                            <b aria-hidden="true" className="tnum font-extrabold">
                                {inTrade(chip.key)}
                            </b>
                        </button>
                    ))}
                    <button
                        type="button"
                        aria-pressed={onlyUnmarked}
                        onClick={() => setOnlyUnmarked((on) => !on)}
                        className={`${chipBase} gap-1.5 ${onlyUnmarked ? chipSelected : chipIdle}`}
                    >
                        Без відмітки
                        <b aria-hidden="true" className="tnum font-extrabold">
                            {pendingCount}
                        </b>
                    </button>
                    {/* The badge counts what is holding people back right now:
                        a filter nobody can see is how a person goes missing
                        from the tablet with nothing on screen to say why. */}
                    <button
                        type="button"
                        onClick={() => setShowAdvancedFilters(true)}
                        aria-label={
                            hiddenFilters > 0
                                ? `Всі фільтри, увімкнено: ${hiddenFilters}`
                                : undefined
                        }
                        className={`${chipBase} ${chipIdle} inline-flex items-center gap-1.5`}
                    >
                        <SlidersHorizontal size={14} aria-hidden="true" />
                        Всі фільтри
                        {hiddenFilters > 0 && (
                            <Badge tone="neutral" size="sm">
                                {hiddenFilters}
                            </Badge>
                        )}
                    </button>
                </div>

                {/* THE SUMMARY. The first half is the day; the second is how
                    much of itself the list is showing: both narrowing filters
                    are persisted and neither is visible from here, so without
                    it a person simply was not on the tablet and nothing said
                    why (docs/frontend.md). */}
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="m-0 text-sm text-ink-muted tabular-nums">
                        <b className="text-ink">
                            {markedCount} з {filteredWorkers.length}
                        </b>{' '}
                        відмічені · {pendingCount} без відмітки · {absentCount} відсутні
                        <span className="text-ink-subtle">
                            {' · посада → прізвище'}
                            {screenNarrows && (
                                <span>
                                    {' · '}Показано {shownWorkers.length} з {rosterInTab}
                                    {isNarrowed && ` · ${narrowing.join(' · ')}`}
                                    {trade !== null &&
                                        ` · лише ${TRADE_CHIPS.find((c) => c.key === trade)?.label.toLowerCase() ?? ''}`}
                                    {onlyUnmarked && ' · лише без відмітки'}
                                </span>
                            )}
                        </span>
                    </p>
                    {/* The ordinary morning in one tap («Р-6»). */}
                    {markEverybodyPresent && (
                        <Button variant="secondary" size="md" onClick={markEverybodyPresent}>
                            Скинути явку
                        </Button>
                    )}
                </div>

                {/* LIST */}
                <div role="list" aria-label="Явка" className="flex flex-col gap-2 pb-12">
                    {shownWorkers.length === 0 && onlyUnmarked && filteredWorkers.length > 0 && (
                        <EmptyState
                            title="Усіх відмічено"
                            description="Без відмітки нікого не лишилось."
                            action={
                                <Button
                                    variant="secondary"
                                    size="md"
                                    onClick={() => setOnlyUnmarked(false)}
                                >
                                    Показати всіх
                                </Button>
                            }
                        />
                    )}
                    {filteredWorkers.length === 0 &&
                        (bothOff ? (
                            // The comment that stood here said the two
                            // switches were «the rail right beside», so no
                            // button was needed. Below `md` the rail is
                            // hidden and that stopped being true («Л-3»).
                            <EmptyState
                                title="Обидва списки вимкнено"
                                description="Увімкніть «Присутні» або «Відсутні», щоб побачити людей."
                                action={
                                    <Button
                                        variant="secondary"
                                        size="md"
                                        onClick={() => setShowAdvancedFilters(true)}
                                        className="md:hidden"
                                    >
                                        Відкрити фільтри
                                    </Button>
                                }
                            />
                        ) : filtersNarrow ? (
                            // The one place the reset is still offered on the
                            // list itself: here the roster is empty, so the
                            // control is not competing with anybody's name
                            // («Р-4»).
                            <EmptyState
                                title="Нікого не знайдено"
                                description="Пошук і фільтр посад разом не залишили жодного працівника."
                                action={
                                    <Button variant="secondary" size="md" onClick={resetFilters}>
                                        Скинути фільтри
                                    </Button>
                                }
                            />
                        ) : rosterTotal === 0 ? (
                            <EmptyState
                                title="Бригади ще немає"
                                description="Жодного працівника не зареєстровано. Відкрийте вкладку «Штат» і додайте першого — він одразу з’явиться тут."
                            />
                        ) : (
                            <EmptyState
                                title={showPresent ? 'Присутніх поки немає' : 'Відсутніх немає'}
                                description={
                                    showPresent
                                        ? `Усі ${onTheOtherList} у списку «Відсутні», а його вимкнено. Перемикач біля прізвища відмічає людину, і вона переходить сюди.`
                                        : `Усі ${onTheOtherList} відмічені як присутні.`
                                }
                                action={
                                    // Turns the other list ON rather than
                                    // swapping to it: with switches the
                                    // way to everybody is both lists on.
                                    showPresent ? (
                                        <Button
                                            variant="secondary"
                                            size="md"
                                            onClick={() => setShowAbsent(true)}
                                        >
                                            Увімкнути «Відсутні»
                                        </Button>
                                    ) : undefined
                                }
                            />
                        ))}

                    {shownWorkers.map((w: WorkerInfo, index: number) => {
                        if (!w?.id) return null;
                        // Management gets no auto-created attendance row: a
                        // missing record means "nobody marked this person yet",
                        // not "present 9h". The row must say so — the first
                        // tap on the chip creates the record as present.
                        const record = attendance[w.id];
                        const isUnmarked = !record;
                        // ...but for management that is the NORMAL state,
                        // every single morning: nobody ticks the director in.
                        // The owner, 22.08.2026: «не красним» — they stay
                        // markable, they just stop alarming.
                        const isPending = isUnmarked && !w.is_management;
                        // Just answered: lit for a moment so the foreman sees
                        // WHICH row took the tap. It outranks every other
                        // border state below.
                        const isJustMarked = justMarked.includes(w.id);
                        const isSelected = selected.has(w.id);
                        const att = record || {
                            isPresent: true,
                            hours: 9,
                            minutes: 0,
                            absence_reason: null,
                        };
                        // Settled by the director: the row shows the figure
                        // and refuses to argue. The database itself says no.
                        const isLocked = Boolean(record?.lockedAt);
                        const specLabel = getWorkerSpec(w);
                        const reason = ABSENCE_CHIPS.find(
                            (f) => f.id === (att.absence_reason || 'truancy'),
                        );
                        // «Р-23»: another foreman handed in something else
                        // about this person — only on a marked, unlocked row.
                        const otherMarks =
                            record && !isLocked ? differingMarks(record, marksByWorker[w.id]) : [];
                        const day = dayByWorker?.get(w.id);
                        const sub = subLine(day, !isUnmarked, specLabel);
                        const output = outputLine(day);
                        const forecast = forecastLine(day);
                        // A heading wherever the post changes. The roster is
                        // already ordered «посада → прізвище» (invariant 28),
                        // so a group is a run, never a regrouping.
                        const prev = shownWorkers[index - 1];
                        const heading =
                            !prev || getWorkerSpec(prev) !== specLabel ? specLabel : null;
                        const groupSize = heading
                            ? shownWorkers.filter((x) => getWorkerSpec(x) === specLabel).length
                            : 0;

                        const chip = isUnmarked
                            ? isPending
                                ? { text: 'Без відмітки', tone: 'bg-warning/15 text-warning' }
                                : {
                                      text: 'Не потребує відмітки',
                                      tone: 'bg-surface-raised text-ink-muted',
                                  }
                            : att.isPresent
                              ? { text: 'На зміні', tone: 'bg-success/15 text-success' }
                              : {
                                    text: reason?.label ?? 'Відсутній',
                                    tone: reason?.chip ?? 'bg-danger/15 text-danger',
                                };

                        const row = (
                            <div
                                role="listitem"
                                data-row
                                // Three columns on a phone with the state and
                                // the hours on a second line; four in one line
                                // from `sm` up, so the chips and the hours of
                                // every row stand on the same two edges.
                                className={`grid items-center gap-x-2 gap-y-1 rounded-md border py-1.5 pr-3 pl-1.5 transition-colors duration-200 sm:min-h-[60px] ${
                                    applyToMany
                                        ? 'grid-cols-[44px_minmax(0,1fr)_44px] sm:grid-cols-[44px_minmax(0,1fr)_44px_auto]'
                                        : 'grid-cols-[minmax(0,1fr)_44px] pl-3 sm:grid-cols-[minmax(0,1fr)_44px_auto]'
                                } ${
                                    isJustMarked
                                        ? 'border-accent bg-accent/10 shadow-1'
                                        : isSelected
                                          ? 'border-accent/55 bg-accent/[0.06]'
                                          : isLocked
                                            ? 'border-accent/40 bg-accent/5'
                                            : 'border-line bg-surface'
                                }`}
                            >
                                {applyToMany && (
                                    <label className="grid h-11 w-11 cursor-pointer place-items-center">
                                        <input
                                            type="checkbox"
                                            className="peer sr-only"
                                            aria-label={`Вибрати: ${w.full_name}`}
                                            checked={isSelected}
                                            onChange={() => toggleSelected(w.id)}
                                        />
                                        <span
                                            aria-hidden="true"
                                            className="grid h-6 w-6 place-items-center rounded-[6px] border-2 border-line-strong text-transparent peer-checked:border-accent peer-checked:bg-accent peer-checked:text-on-accent peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-accent"
                                        >
                                            <Check size={16} strokeWidth={3} />
                                        </span>
                                    </label>
                                )}

                                {/* Face, name and the day under it are ONE
                                    target that opens the card (owner,
                                    28.08.2026). The label spells out what the
                                    button covers — an aria-label replaces the
                                    content it wraps. */}
                                <button
                                    type="button"
                                    aria-label={
                                        `Картка працівника: ${w.full_name}, ${specLabel}` +
                                        (w.trial_days != null && w.trial_required != null
                                            ? `, стажування ${trialCount(w.trial_days, w.trial_required)}`
                                            : '') +
                                        (isLocked ? ', явку закріпило керівництво' : '')
                                    }
                                    onClick={() => openProfile(w.id)}
                                    className="flex min-w-0 items-start gap-2.5 rounded-md p-1 text-left transition-colors duration-100 hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                                >
                                    <Avatar
                                        name={w.full_name}
                                        src={workerPhotoUrl(w.id, 'thumb', w.photo_version)}
                                        size="sm"
                                        className="mt-0.5"
                                    />
                                    <span className="flex min-w-0 flex-col gap-px">
                                        <span
                                            data-name
                                            className="text-[15px] leading-snug font-semibold break-words text-ink"
                                        >
                                            {w.full_name}
                                        </span>
                                        <span className="text-[12.5px] leading-snug text-ink-subtle tabular-nums">
                                            <span>{sub.where}</span>
                                            {sub.rest && ` · ${sub.rest}`}
                                        </span>
                                        {output && (
                                            <span className="text-sm text-ink-muted tabular-nums">
                                                {output.words}{' '}
                                                <b className="font-extrabold text-ink">
                                                    {output.count}
                                                </b>{' '}
                                                шт
                                            </span>
                                        )}
                                        {forecast && (
                                            <span
                                                data-forecast
                                                className={`text-[12.5px] leading-snug tabular-nums ${
                                                    forecast.late
                                                        ? 'text-warning'
                                                        : 'text-ink-subtle'
                                                }`}
                                            >
                                                {forecast.text}
                                            </span>
                                        )}
                                        {/* «Э-4»: «3 з 5» — the trainee's counted
                                            days; and who settled a locked mark. */}
                                        {((w.trial_days != null && w.trial_required != null) ||
                                            isLocked) && (
                                            <span className="mt-0.5 flex flex-wrap gap-1.5">
                                                {w.trial_days != null &&
                                                    w.trial_required != null && (
                                                        <span
                                                            className="w-fit rounded-full bg-warning/15 px-2 py-0.5 text-xs font-semibold whitespace-nowrap text-warning"
                                                            title="Відмічено днів стажування з потрібних"
                                                        >
                                                            {trialCount(
                                                                w.trial_days,
                                                                w.trial_required,
                                                            )}
                                                        </span>
                                                    )}
                                                {isLocked && (
                                                    <span className="flex w-fit items-center gap-1 rounded-full bg-accent/10 px-2 py-0.5 text-xs font-semibold whitespace-nowrap text-accent-text">
                                                        <Lock size={12} aria-hidden="true" />
                                                        Закріплено керівництвом
                                                    </span>
                                                )}
                                            </span>
                                        )}
                                    </span>
                                </button>

                                {/* The note: its own control, outside the card
                                    target. Accent when a note exists — the
                                    foreman's own or another foreman's. */}
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    className={`shrink-0 ${
                                        record?.comment || othersByWorker[w.id]?.length
                                            ? 'text-accent-text'
                                            : 'text-ink-subtle'
                                    }`}
                                    aria-label={`Коментар: ${w.full_name}`}
                                    onClick={() => openCommentModal(w)}
                                >
                                    <MessageSquare
                                        size={18}
                                        aria-hidden="true"
                                        fill={
                                            record?.comment || othersByWorker[w.id]?.length
                                                ? 'currentColor'
                                                : 'none'
                                        }
                                    />
                                </Button>

                                {/* The state and the hours: one right edge for
                                    every chip, one left edge for every hours
                                    field. */}
                                <div
                                    data-tail
                                    className={`grid grid-cols-[minmax(0,1fr)_160px] items-center gap-2.5 ${
                                        applyToMany ? 'col-span-2 col-start-2' : 'col-span-2'
                                    } sm:col-span-1 sm:col-start-auto`}
                                >
                                    <span className="flex min-w-0 items-center justify-end gap-2.5">
                                        {/* «Р-5»: back to «Без відмітки», not to an
                                        absence payroll pays out. No confirm:
                                        the next tap marks them again. */}
                                        {clearAttendance && !isUnmarked && !isLocked && (
                                            <Button
                                                variant="ghost"
                                                size="icon"
                                                className="shrink-0 text-ink-subtle"
                                                aria-label={`Зняти відмітку: ${w.full_name}`}
                                                title="Зняти відмітку"
                                                onClick={() => clearAttendance(w.id)}
                                            >
                                                <RotateCcw size={16} aria-hidden="true" />
                                            </Button>
                                        )}
                                        {/* The state chip IS the presence switch:
                                        one tap marks present, the next asks
                                        for the reason of an absence. */}
                                        <button
                                            type="button"
                                            role="switch"
                                            data-chip
                                            aria-checked={isUnmarked ? false : att.isPresent}
                                            aria-label={`Присутність: ${w.full_name}`}
                                            disabled={isLocked}
                                            onClick={() => {
                                                // Unmarked: the first tap records
                                                // presence — the fallback `att` is a
                                                // display default, not a mark.
                                                if (isUnmarked) toggleAttendance(w.id);
                                                else if (att.isPresent && onRequireAbsenceReason)
                                                    onRequireAbsenceReason(w);
                                                else toggleAttendance(w.id);
                                            }}
                                            className={`inline-flex min-h-11 shrink-0 items-center rounded-full px-3.5 text-[13.5px] font-semibold whitespace-nowrap transition-colors duration-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:cursor-not-allowed ${chip.tone}`}
                                        >
                                            {chip.text}
                                        </button>
                                    </span>
                                    {!isUnmarked && att.isPresent ? (
                                        <span
                                            data-hours
                                            className="flex w-full items-center gap-1 text-sm text-ink-muted"
                                        >
                                            <span className="w-12">
                                                <Input
                                                    inputSize="sm"
                                                    aria-label={`Годин: ${w.full_name}`}
                                                    type="text"
                                                    inputMode="numeric"
                                                    pattern="[0-9]*"
                                                    disabled={isLocked}
                                                    value={att.hours}
                                                    onChange={(e) =>
                                                        handleHoursChange(w.id, e.target.value)
                                                    }
                                                    onBlur={() => handleHoursBlur(w.id)}
                                                    className="tnum h-11 px-1 text-center font-semibold"
                                                />
                                            </span>
                                            год
                                            {/* The minutes are the second box,
                                                drawn as the hours are: the set
                                                stays four values, so a native
                                                select, without the arrow the
                                                primitive paints. */}
                                            <span className="w-12">
                                                <select
                                                    aria-label={`Хвилин: ${w.full_name}`}
                                                    disabled={isLocked}
                                                    value={att.minutes}
                                                    onChange={(e) =>
                                                        handleMinutesChange(
                                                            w.id,
                                                            parseInt(e.target.value),
                                                        )
                                                    }
                                                    className="tnum h-11 w-full cursor-pointer appearance-none rounded-md border border-line bg-surface-raised px-1 text-center text-sm font-semibold text-ink [text-align-last:center] focus:border-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:cursor-not-allowed disabled:opacity-50"
                                                >
                                                    {MINUTE_OPTIONS.map((o) => (
                                                        <option key={o.value} value={o.value}>
                                                            {o.label}
                                                        </option>
                                                    ))}
                                                </select>
                                            </span>
                                            хв
                                        </span>
                                    ) : (
                                        <span
                                            data-hours
                                            aria-label="годин немає"
                                            className="flex w-full items-center"
                                        >
                                            <span className="grid h-11 min-w-12 place-items-center rounded-sm border border-dashed border-line-strong px-2 text-ink-subtle">
                                                —
                                            </span>
                                        </span>
                                    )}
                                </div>
                            </div>
                        );

                        const head = heading && (
                            <p className="m-0 mt-2 px-1 text-xs font-semibold tracking-[0.06em] text-ink-subtle uppercase first:mt-0">
                                {`${heading} · ${groupSize}`}
                            </p>
                        );
                        if (otherMarks.length === 0)
                            return (
                                <Fragment key={w.id}>
                                    {head}
                                    {row}
                                </Fragment>
                            );
                        return (
                            <Fragment key={w.id}>
                                {head}
                                <div className="flex flex-col gap-1">
                                    {row}
                                    <OtherMarkLine
                                        personName={w.full_name}
                                        marks={otherMarks}
                                        onNotify={
                                            notifyConflict ? () => notifyConflict(w.id) : undefined
                                        }
                                    />
                                </div>
                            </Fragment>
                        );
                    })}
                </div>
            </div>

            {applyToMany && selectedWorkers.length > 0 && !batchOpen && (
                <SelectionBar
                    count={selectedWorkers.length}
                    onClear={() => setSelected(new Set())}
                    onOpen={() => setBatchOpen(true)}
                />
            )}
            {applyToMany && batchOpen && selectedWorkers.length > 0 && (
                <BatchPopup
                    names={selectedWorkers.map((w) => w.full_name)}
                    onClose={() => setBatchOpen(false)}
                    onApply={async (choice) => {
                        const outcome = await applyToMany(
                            selectedWorkers.map((w) => w.id),
                            choice,
                        );
                        if (!outcome.refused) setSelected(new Set());
                        return outcome;
                    }}
                />
            )}
        </div>
    );
}
