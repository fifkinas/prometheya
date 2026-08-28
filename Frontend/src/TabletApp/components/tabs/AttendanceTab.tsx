import { useState, useMemo } from 'react';
import { Lock, MessageSquare, Search, SlidersHorizontal } from 'lucide-react';
import type { OtherForemanComment, WorkerInfo } from '@/types';
import { getWorkerSpec, TRADE_GROUPS, tradeGroupOf } from '@/lib/roles';
import { useForemanStore } from '@/store/useForemanStore';
import {
    Avatar,
    Button,
    EmptyState,
    Input,
    Modal,
    Select,
    Switch,
    TabPanel,
    Tabs,
} from '@/components/ui';
import { workerPhotoUrl } from '@/api/workerPhotos.api';

import AdvancedFiltersModal from '@/TabletApp/components/modals/AdvancedFiltersModal';
import MyAttendanceBlock from '@/TabletApp/components/tabs/MyAttendanceBlock';
import WorkerInfoModal from '@/TabletApp/components/modals/WorkerInfoModal';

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
const ABSENCE_CHIPS = [
    { id: 'sick', label: 'Лікарняний', chip: 'bg-info/15 text-info' },
    { id: 'vacation', label: 'Відпустка', chip: 'bg-success/15 text-success' },
    { id: 'personal', label: 'Відгул', chip: 'bg-accent/10 text-accent-text' },
    { id: 'truancy', label: 'Прогул', chip: 'bg-danger/15 text-danger' },
];

const PRESENCE_TABS = [
    { id: 'present', label: 'Присутні' },
    { id: 'absent', label: 'Відсутні' },
];

const MINUTE_OPTIONS = [
    { value: 0, label: '00' },
    { value: 15, label: '15' },
    { value: 30, label: '30' },
    { value: 45, label: '45' },
];

/**
 * The chips over «Групи посад», and nothing about who is in them.
 *
 * Membership used to be six spec keys written out here, which meant a post a
 * director invented — the very thing «Довідник посад» exists for — could not
 * be management however it was set up, and landed under «Інші» beside the
 * packers. The trades come from TRADE_GROUPS, shared with the output picker;
 * management comes from the server, on the people themselves.
 */
const MACRO_CATS = [
    { key: 'MANAGEMENT', label: 'Керівництво' },
    ...TRADE_GROUPS.map((group) => ({ key: group.key, label: group.peopleLabel })),
    { key: 'WORKERS', label: 'Інші' },
];

// min-h-11: these are tapped with gloves on all shift; 34px was the smallest
// target on the whole tablet (live-browser pass, 26.08.2026).
const chipBase =
    'inline-flex min-h-11 shrink-0 cursor-pointer items-center rounded-full border px-4 py-1.5 text-sm font-semibold transition-colors duration-100';
const chipSelected = 'border-accent/30 bg-accent/10 text-accent-text';
const chipIdle = 'border-line text-ink-muted hover:text-ink';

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
    /** Notes other foremen left today — read-only in the comment modal. */
    othersComments: OtherForemanComment[];
    toggleAttendance: (workerId: number) => void;
    handleHoursChange: (workerId: number, value: string) => void;
    handleHoursBlur: (workerId: number) => void;
    handleMinutesChange: (workerId: number, value: number) => void;
    deleteWorker: (workerId: number, mode: 'archive' | 'delete') => void;
    onRequireAbsenceReason?: (worker: WorkerInfo) => void;
    onSaveComment: (workerId: number, text: string) => void;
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
    othersComments,
    toggleAttendance,
    handleHoursChange,
    handleHoursBlur,
    handleMinutesChange,
    deleteWorker,
    onRequireAbsenceReason,
    onSaveComment,
}: AttendanceTabProps) {
    const {
        showPresent,
        setShowPresent,
        setShowAbsent,
        activeFilters,
        toggleFilter,
        setFiltersBatch,
        clearRosterFilters,
        searchQuery,
        setSearchQuery,
        infoModalWorker,
        setInfoModalWorker,
    } = useForemanStore();
    const [showAdvancedFilters, setShowAdvancedFilters] = useState(false);
    // The comment modal: which worker's note is open, and the draft text.
    const [commentWorker, setCommentWorker] = useState<WorkerInfo | null>(null);
    const [commentDraft, setCommentDraft] = useState('');

    const othersByWorker = useMemo(() => {
        const map: Record<number, OtherForemanComment[]> = {};
        othersComments.forEach((c) => {
            (map[c.worker_id] ??= []).push(c);
        });
        return map;
    }, [othersComments]);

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
                : (tradeGroupOf(spec)?.key ?? 'WORKERS');
            cats[key]?.push(spec);
        });
        return cats;
    }, [availableSpecs, managementSpecs]);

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

    // The post filter or the search box is holding somebody back. The presence
    // tab deliberately is not part of this: it is on screen and selected.
    const isNarrowed = filteredWorkers.length < rosterInTab;

    // The presence strip is a real tab set — it swaps which roster you are
    // looking at — so it needs its panel. Without one the tabs advertised
    // `aria-controls="panel-present"` at nothing, and a screen reader
    // following the reference landed nowhere.
    const presenceFilter = showPresent ? 'present' : 'absent';

    // An empty list means one of three different things, and each one has a
    // different next step: a filter is holding people back, everybody is on
    // the other tab, or nobody has been registered at all. One line —
    // «Співробітників не знайдено» — was said to all three of them and
    // answered none (C-15).
    const rosterTotal = tabCounts.present + tabCounts.absent;
    const onTheOtherTab = showPresent ? tabCounts.absent : tabCounts.present;

    // The counters live on the tabs rather than beside them: «Присутні 12»
    // answers the question the tab is asking, and the line below the search box
    // is already spoken for by the filter warning.
    const presenceTabs = useMemo(
        () =>
            PRESENCE_TABS.map((tab) => ({
                ...tab,
                badge: tab.id === 'present' ? tabCounts.present : tabCounts.absent,
            })),
        [tabCounts],
    );

    return (
        <div className="w-full flex flex-col lg:flex-row gap-6 items-start animate-fade-in">
            <AdvancedFiltersModal
                isOpen={showAdvancedFilters}
                onClose={() => setShowAdvancedFilters(false)}
                availableSpecs={availableSpecs}
                activeFilters={activeFilters}
                toggleFilter={toggleFilter}
            />
            <WorkerInfoModal
                worker={infoModalWorker}
                onClose={() => setInfoModalWorker(null)}
                onRemove={(id, mode) => {
                    deleteWorker(id, mode);
                    setInfoModalWorker(null);
                }}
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

            {/* LEFT COLUMN (FILTERS) */}
            <div className="w-full lg:w-[240px] shrink-0 flex flex-col gap-5 lg:sticky lg:top-6">
                {/* Status */}
                <div className="flex flex-col gap-2">
                    <span className="overline pl-1">Статус</span>
                    {/* `fill`: two tabs sharing the 240px rail. Left to size
                        themselves they wanted ~260px and «Відсутні» was cut
                        off at the rail's edge, silently — the strip hides its
                        own scrollbar. */}
                    <Tabs
                        tabs={presenceTabs}
                        active={presenceFilter}
                        onChange={(id) => {
                            setShowPresent(id === 'present');
                            setShowAbsent(id === 'absent');
                        }}
                        size="lg"
                        fill
                    />
                </div>

                {/* Groups */}
                <div className="flex flex-col gap-2">
                    <span className="overline pl-1">Групи посад</span>
                    {/* Wrap, don't scroll: a horizontal scroller on a phone is
                        invisible, so the last chip simply looked cut off mid-word
                        and nobody knew there was more past the edge. */}
                    <div className="flex flex-row flex-wrap lg:flex-col lg:flex-nowrap gap-2 pb-1">
                        {/* Only the groups somebody on this roster belongs to.
                            An empty group used to render in the same grey as a
                            group the foreman had switched off, and swallow the
                            tap — indistinguishable from a broken button, and
                            reported as one (owner, 28.08.2026). «Комплектувальники»
                            is the standing case: the group is the single post
                            `assembler`, which nobody in the plant holds. */}
                        {MACRO_CATS.filter((cat) => (categorySpecs[cat.key]?.length ?? 0) > 0).map(
                            (cat) => {
                                const isActive = isCategoryActive(cat.key);
                                return (
                                    <button
                                        key={cat.key}
                                        aria-pressed={isActive}
                                        onClick={() => toggleCategory(cat.key)}
                                        className={`${chipBase} ${isActive ? chipSelected : chipIdle}`}
                                    >
                                        {cat.label}
                                    </button>
                                );
                            },
                        )}
                        <button
                            onClick={() => setShowAdvancedFilters(true)}
                            className={`${chipBase} ${chipIdle} inline-flex items-center gap-1.5`}
                        >
                            <SlidersHorizontal size={14} aria-hidden="true" />
                            Всі фільтри
                        </button>
                    </div>
                </div>
            </div>

            {/* RIGHT COLUMN (LIST) */}
            <div className="flex-1 min-w-0 flex flex-col gap-4 w-full">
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
                    <div className="relative">
                        <div className="pointer-events-none absolute inset-y-0 left-4 flex items-center">
                            <Search size={16} aria-hidden="true" className="text-ink-muted" />
                        </div>
                        <Input
                            aria-label="Пошук працівника"
                            placeholder="Пошук працівника (напр. Іван)…"
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            className="pl-11"
                        />
                    </div>
                </div>

                {/* HOW MUCH OF ITSELF THE LIST IS SHOWING. Both narrowing
                    filters are persisted and neither is visible from here, so
                    without this line a person simply was not on the tablet and
                    nothing said why (docs/frontend.md). */}
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-ink-muted">
                        Показано {filteredWorkers.length} з {rosterInTab}
                        {isNarrowed && ' · увімкнено фільтр'}
                    </span>
                    {isNarrowed && (
                        <Button variant="secondary" size="md" onClick={clearRosterFilters}>
                            Показати всіх
                        </Button>
                    )}
                </div>

                {/* LIST */}
                <TabPanel id={presenceFilter} active={presenceFilter}>
                    <div className="flex flex-col gap-2.5 pb-12">
                        {filteredWorkers.length === 0 &&
                            (isNarrowed ? (
                                // No button of its own: «Показати всіх» is
                                // already directly above, and two identical
                                // controls a centimetre apart is worse than one.
                                <EmptyState
                                    title="Нікого не знайдено"
                                    description="Пошук і фільтр посад разом не залишили жодного працівника — поверніть їх кнопкою «Показати всіх» вище."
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
                                            ? `Усі ${onTheOtherTab} у вкладці «Відсутні». Перемикач біля прізвища відмічає людину, і вона переходить сюди.`
                                            : `Усі ${onTheOtherTab} відмічені як присутні.`
                                    }
                                    action={
                                        showPresent ? (
                                            <Button
                                                variant="secondary"
                                                size="md"
                                                onClick={() => {
                                                    setShowPresent(false);
                                                    setShowAbsent(true);
                                                }}
                                            >
                                                Відкрити «Відсутні»
                                            </Button>
                                        ) : undefined
                                    }
                                />
                            ))}

                        {filteredWorkers.map((w: WorkerInfo) => {
                            if (!w?.id) return null;
                            // Management gets no auto-created attendance row: a
                            // missing record means "nobody marked this person yet",
                            // not "present 9h". The row must say so — the first
                            // switch tap creates the record as present.
                            const record = attendance[w.id];
                            const isUnmarked = !record;
                            // ...but for management that is the NORMAL state,
                            // every single morning: nobody ticks the director
                            // in. Painting it as a warning meant the same rows
                            // shouted from the top of the list every day, and a
                            // warning that is always on is a warning nobody
                            // reads. The owner, 22.08.2026: «не красным».
                            // They stay markable — the switch works exactly
                            // as before — they just stop alarming.
                            const isPending = isUnmarked && !w.is_management;
                            // Just answered: held on this tab and lit up for a
                            // moment so the foreman sees WHICH row took the
                            // tap. It outranks every other border state below
                            // — for that moment the row's own news is the most
                            // important thing about it.
                            const isJustMarked = justMarked.includes(w.id);
                            const att = record || {
                                isPresent: true,
                                hours: 9,
                                minutes: 0,
                                absence_reason: null,
                            };
                            // Settled by the director: the row shows the figure
                            // and refuses to argue. Nothing on the tablet can
                            // overwrite it — the database itself says no.
                            const isLocked = Boolean(record?.lockedAt);
                            const specLabel = getWorkerSpec(w);
                            const reason = ABSENCE_CHIPS.find(
                                (f) => f.id === (att.absence_reason || 'truancy'),
                            );

                            return (
                                <div
                                    key={w.id}
                                    // A row still waiting for somebody's decision is
                                    // highlighted so it cannot be scrolled past.
                                    // Management is not one of those — see
                                    // `isPending` above.
                                    //
                                    // Two storeys below `sm`, one line from `sm` up.
                                    // As a single line on a phone the five zones
                                    // (info, name, comment, clock, switch) needed
                                    // ~330px of the ~366px available, so the name —
                                    // the only reason this screen exists — was left
                                    // with 36px and rendered as «Кв…».
                                    className={`flex flex-col gap-2 rounded-md border px-3 py-2 transition-colors duration-200 sm:min-h-[56px] sm:flex-row sm:items-center sm:gap-3 sm:py-0 ${
                                        isJustMarked
                                            ? 'border-accent bg-accent/10 shadow-1'
                                            : isPending
                                              ? 'border-warning/50 bg-warning/5'
                                              : isLocked
                                                ? 'border-accent/40 bg-accent/5'
                                                : 'border-line bg-surface'
                                    }`}
                                >
                                    {/* Upper storey: who this row is about. */}
                                    <div className="flex min-w-0 items-center gap-1 sm:flex-1 sm:gap-2">
                                        {/* Face and name are ONE target, not two.
                                            They said the same thing and did the
                                            same thing, and the face was 44px of
                                            it while the name — the part a foreman
                                            actually aims at — did nothing at all
                                            (owner, 28.08.2026). The label spells
                                            out everything the button now covers
                                            — an aria-label replaces the content
                                            it wraps, so the post and the lock
                                            have to be said here or not at all. */}
                                        <button
                                            type="button"
                                            aria-label={
                                                `Картка працівника: ${w.full_name}, ${specLabel}` +
                                                (isLocked ? ', явку закріпило керівництво' : '')
                                            }
                                            onClick={() => setInfoModalWorker(w)}
                                            className="-mx-1 flex min-w-0 flex-1 items-center gap-2 rounded-md px-1 py-1.5 text-left transition-colors duration-100 hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent sm:gap-3"
                                        >
                                            <Avatar
                                                name={w.full_name}
                                                src={workerPhotoUrl(w.id, 'thumb', w.photo_version)}
                                                size="sm"
                                            />

                                            <span className="flex min-w-0 flex-1 flex-col gap-0.5 sm:flex-row sm:items-center sm:gap-2">
                                                <span className="min-w-0 break-words text-base font-semibold text-ink sm:truncate">
                                                    {w.full_name}
                                                </span>
                                                {/* shrink-0 + nowrap: without them the badge
                                                    wrapped inside a container narrower than
                                                    itself and painted over the button beside
                                                    it. */}
                                                <span className="w-fit shrink-0 rounded-full bg-surface-raised px-2 py-0.5 text-xs whitespace-nowrap text-ink-muted">
                                                    {specLabel}
                                                </span>
                                                {/* Says who decided, so the foreman
                                                    does not spend the shift tapping
                                                    a control that will not move. */}
                                                {isLocked && (
                                                    <span className="flex w-fit shrink-0 items-center gap-1 rounded-full bg-accent/10 px-2 py-0.5 text-xs font-semibold whitespace-nowrap text-accent-text">
                                                        <Lock size={12} aria-hidden="true" />
                                                        Закріплено керівництвом
                                                    </span>
                                                )}
                                            </span>
                                        </button>

                                        {/* The seam. Without it the row is one
                                            long tappable band and nothing says
                                            where the card ends and the note
                                            begins. */}
                                        <span
                                            aria-hidden="true"
                                            className="h-6 w-px shrink-0 bg-line"
                                        />

                                        <Button
                                            variant="ghost"
                                            size="icon"
                                            className={`shrink-0 ${
                                                record?.comment || othersByWorker[w.id]?.length
                                                    ? 'text-accent-text'
                                                    : 'text-ink-subtle'
                                            }`}
                                            aria-label={`Коментар: ${w.full_name}`}
                                            // Accent when a note exists — the foreman's own or
                                            // another foreman's — so it cannot be missed.
                                            onClick={() => openCommentModal(w)}
                                        >
                                            <MessageSquare
                                                size={16}
                                                aria-hidden="true"
                                                fill={
                                                    record?.comment || othersByWorker[w.id]?.length
                                                        ? 'currentColor'
                                                        : 'none'
                                                }
                                            />
                                        </Button>
                                    </div>

                                    {/* Lower storey on a phone, the tail of the line
                                        from `sm` up: what was decided about them. */}
                                    <div className="flex shrink-0 items-center justify-end gap-2 pl-11 sm:gap-3 sm:pl-0">
                                        {isUnmarked ? (
                                            <span
                                                className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-semibold whitespace-nowrap ${
                                                    isPending
                                                        ? 'bg-warning/15 text-warning'
                                                        : 'bg-surface-raised text-ink-muted'
                                                }`}
                                            >
                                                {isPending
                                                    ? 'Не відмічено'
                                                    : 'Не потребує відмітки'}
                                            </span>
                                        ) : att.isPresent ? (
                                            <div className="flex shrink-0 items-center gap-1">
                                                <span
                                                    aria-hidden="true"
                                                    className="mr-1 text-xs font-semibold text-ink-subtle sm:hidden"
                                                >
                                                    Годин
                                                </span>
                                                {/* h-11 on top of sm: sm text
                                                    metrics fit the 64px cell,
                                                    but its 42px height is 2px
                                                    under the 44 a gloved hand
                                                    gets everywhere else in
                                                    this row. */}
                                                <div className="w-16">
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
                                                        className="tnum h-11 px-2 text-center"
                                                    />
                                                </div>
                                                <span
                                                    aria-hidden="true"
                                                    className="text-sm font-semibold text-ink-muted"
                                                >
                                                    :
                                                </span>
                                                <div className="w-[4.75rem]">
                                                    <Select
                                                        selectSize="sm"
                                                        aria-label={`Хвилин: ${w.full_name}`}
                                                        disabled={isLocked}
                                                        value={att.minutes}
                                                        onChange={(e) =>
                                                            handleMinutesChange(
                                                                w.id,
                                                                parseInt(e.target.value),
                                                            )
                                                        }
                                                        options={MINUTE_OPTIONS}
                                                        className="tnum h-11 pl-2 pr-7 text-center"
                                                    />
                                                </div>
                                            </div>
                                        ) : (
                                            <span
                                                className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-semibold whitespace-nowrap ${reason?.chip ?? 'bg-danger/15 text-danger'}`}
                                            >
                                                {reason?.label ?? 'Відсутній'}
                                            </span>
                                        )}

                                        <Switch
                                            className="shrink-0"
                                            // The track is 48×28 and carries no
                                            // visible label here, so that was the
                                            // whole target — in a row where every
                                            // other control is 44 tall.
                                            hitArea
                                            label={
                                                <span className="sr-only">{`Присутність: ${w.full_name}`}</span>
                                            }
                                            disabled={isLocked}
                                            checked={isUnmarked ? false : att.isPresent}
                                            onChange={() => {
                                                // Unmarked: first tap records presence — the
                                                // fallback `att` above is only a display
                                                // default, not a mark to flip into absence.
                                                if (isUnmarked) toggleAttendance(w.id);
                                                else if (att.isPresent && onRequireAbsenceReason)
                                                    onRequireAbsenceReason(w);
                                                else toggleAttendance(w.id);
                                            }}
                                        />
                                    </div>
                                </div>
                            );
                        })}
                    </div>
                </TabPanel>
            </div>
        </div>
    );
}
