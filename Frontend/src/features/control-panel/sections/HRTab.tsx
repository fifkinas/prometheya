import { useMemo, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { CalendarDays, FileSpreadsheet, Pencil } from 'lucide-react';

import {
    Avatar,
    Badge,
    Button,
    Card,
    EmptyState,
    Input,
    StatCard,
    useToast,
} from '@/components/ui';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import type { BadgeTone } from '@/components/ui';
import { directorApi } from '@/api/director.api';
import DayMarksModal from '@/features/control-panel/sections/widgets/DayMarksModal';
import ConflictBand from '@/features/control-panel/sections/widgets/ConflictBand';
import {
    ABSENCE_REASONS,
    ROSTER_STATE_FILTERS,
    formatMarkClock,
    formatTime,
    matchesStatusFilter,
    resolveAttendanceStatus,
    shortenName,
    type AbsenceReasonId,
    type AttendanceStatusKind,
    type RosterStatusFilter,
} from './director.utils';
import {
    UNORDERED_SPEC,
    canManageRank,
    compareWorkers,
    getRoleLabel,
    normalizeRoleKey,
    rankOf,
} from '@/lib/roles';
import { EMPLOYMENT_TINT, type EmploymentKind } from '@/lib/employment';
import { useUiSettings } from '@/features/auth/hooks/useUiSettings';
import { formatFullDate, formatStartDate, hasStarted, todayLocalISO } from '@/lib/date';
import type { DashboardData } from './useDirectorData';
import type { LiveAttendanceRow } from '@/api/director.api';

interface HRTabProps {
    data: DashboardData;
    /** «Показати чернетки» is on — the numbers include unsubmitted shifts. */
    showDrafts: boolean;
    /**
     * The day on screen. The control lives in this card, the state lives on the
     * page: the same date drives the dashboard query, and on `/hr-dashboard` it
     * used to be nailed to today — a calendar with no way to pick a day is not
     * a calendar (owner, 19.08.2026).
     */
    attDate: string;
    setAttDate: (date: string) => void;
    /** Offer the Excel button — the holder needs `download_excel`. */
    canDownload: boolean;
    /**
     * Open a person — the one card of the panel («Р-27d» 3d-1, R4), where
     * HR's «Картка працівника» folded in. Without it a card opens nothing.
     */
    onOpenPerson?: ((workerId: number) => void) | undefined;
    /**
     * The SYSTEM role of whoever is looking, so the same rank ladder the
     * backend enforces decides which cards offer «Змінити посаду».
     *
     * An HR manager (rank 4 since 27.08.2026) may re-post anybody standing
     * BELOW her and nobody else — the foreman yes, «Керівник зміни» at rank 5
     * no; a card that offered the button and then answered 403 would be the
     * screen telling her she has a right she does not have.
     */
    viewerRole: string;
    /**
     * The rank of that bundle, as the server computed it («Л-2d», fix 8).
     *
     * The code alone could not answer it: `SYSTEM_ROLE_RANK` has no row for the
     * post bundle a foreman wears, so this screen read rank 0 for him and drew
     * «Змінити посаду» on the card of somebody the server refuses — precisely
     * the mismatch the rank ladder exists to prevent. `null` for an older
     * server, and then the table decides as before.
     */
    viewerRank?: number | null;
    /**
     * The payroll number of whoever is looking. The calendar leaves them out
     * of their own day for the same reason the roster does — see the loop in
     * `roster` below. `null` hides nobody.
     */
    viewerCode: string | null;
}

/**
 * One row of the calendar: a person, and what the plant knows about their day.
 *
 * `kind` includes `unmarked`, and that is the whole point of this rewrite. The
 * list used to be built by walking `liveAttendance` and skipping every row
 * whose status came back unmarked — so a person nobody had decided about was
 * not merely unlabelled, they were absent from the screen entirely — while the
 * owner asked for «сразу весь список всех» on 19.08.2026, the people who are
 * here and the people who are not. The roster («Персонал та явка») has walked
 * `workers` and looked attendance up by id since batch 12; this is the same
 * move, in the one place that was still doing it backwards.
 */
interface Person {
    kind: AttendanceStatusKind;
    workerId: number;
    name: string;
    /** Which photograph is current, or null for the initials circle. */
    photoVersion: number | null;
    /** Raw specialization key — `getRoleLabel` names it at render time. */
    role: string;
    specOrder: number;
    /**
     * «Офіційно» / «неофіційно» / «стажер», or null.
     *
     * Null carries two different facts that look the same here: the card has
     * no answer yet, or this viewer may not have one — the server ships the
     * column only to holders of export_salary. Both are drawn as no tint,
     * which is right for each: a foreman sees the calendar he always saw.
     */
    employmentKind: EmploymentKind | null;
    /**
     * The first working day, ISO, or null. Null on two different grounds, the
     * same two as `employmentKind`: nobody has filled it in (the backfill
     * found no attendance for this person), or the viewer is not office and
     * the column never left the server.
     */
    employedSince: string | null;
    /** Ready to render: an absence reason, the hours worked, or a dash. */
    statusLabel: string;
    statusTone: BadgeTone;
    /** Set for an absentee — what the four reason counters tally. */
    reasonId: AbsenceReasonId | null;
    foreman: string;
    /** «09:14», or '' when the row predates `attendances.marked_at`. */
    markedClock: string;
    isPreliminary: boolean;
    /** May the person looking at this card change this person's post? */
    canEditSpec: boolean;
}

export default function HRTab({
    data,
    showDrafts,
    attDate,
    setAttDate,
    canDownload,
    viewerRole,
    viewerRank = null,
    viewerCode,
    onOpenPerson,
}: HRTabProps) {
    const { liveAttendance, workers } = data;
    const toast = useToast();
    const [searchQuery, setSearchQuery] = useState('');
    const [selectedSpec, setSelectedSpec] = useState('');
    // «Всі» — the whole roster — is the default the owner asked for. It used to
    // be «Відсутні», which is the question this tab was born for and stopped
    // being the only one it is asked.
    const [statusFilter, setStatusFilter] = useState<RosterStatusFilter>('all');
    // '' is «всі», and it is separate from the status pills on purpose: how
    // somebody is employed and whether they came in today are different
    // questions, and folding the second into the first row of pills would make
    // «Офіційно» look like an attendance state.
    const [employmentFilter, setEmploymentFilter] = useState<'' | EmploymentKind>('');

    // The owner, 20.08.2026: «поменять ему спецификацию прям на заводе».
    // Trainees become solderers on the day it happens, and the person who has
    // to record it is standing in the shop with this screen open.
    //
    // Since 21.08.2026 that click opens the whole card rather than one
    // dropdown — post, payroll number, phone and mail — because HR is now
    // where a person is managed end to end. Since «Р-27d» 3d-1 the card is
    // the panel's one person card (`onOpenPerson`), the same from every list.
    const setEditingId = (workerId: number) => onOpenPerson?.(workerId);

    /**
     * Whose day is open, on a date that is already over.
     *
     * On a closed date the question a person opens a card to ask is about the
     * DAY, not about the person: «чому шість годин, а не вісім», and the
     * answer is usually that two foremen wrote two different numbers. The card
     * has room for one marker — the one the merge would take — so the day
     * itself needs a screen. On today, the click still opens the personnel
     * card straight away, which is what this calendar has always been for.
     */
    const [dayOf, setDayOf] = useState<number | null>(null);
    const isPastDay = attDate < todayLocalISO();

    const download = useMutation({
        mutationFn: () =>
            directorApi.downloadAttendanceMerge(attDate, showDrafts ? 'preview' : 'final'),
        onError: (error: Error) => toast.error(error.message || 'Помилка вивантаження', 6000),
    });

    // Keyed by id, not by full_name: two workers sharing a name are two people,
    // and ix_workers_full_name_lower is deliberately not unique.
    const attendanceById = useMemo(() => {
        const map = new Map<number, LiveAttendanceRow>();
        for (const row of liveAttendance) map.set(row.worker_id, row);
        return map;
    }, [liveAttendance]);

    /**
     * The whole roster, each person carrying their status for the day.
     *
     * Stealth-level workers are left out the way `RosterPanel` leaves them out
     * of its main grid: they are a director's business, and this screen is the
     * one an HR manager holds with no other rights at all.
     */
    const roster = useMemo(() => {
        const rank = rankOf(viewerRank, viewerRole);
        const result: Person[] = [];
        for (const worker of workers) {
            if (worker.is_hidden) continue;
            // Not on the floor on the day being looked at. Compared against
            // `attDate` rather than today: on 05.09, looking back at 28.08,
            // somebody who started on 01.09 was not in that day's crew.
            if (!hasStarted(worker.starts_on, attDate)) continue;
            // The same rule as the tablet roster and the director's board: a
            // person is not in their own attendance list unless the dossier
            // switch says so. Read from the switch, never from the attendance,
            // so no mark can ever add or remove a row.
            if (!worker.can_mark_self && worker.unique_code === viewerCode) continue;

            const status = resolveAttendanceStatus(attendanceById.get(worker.id));
            const absent = status.kind === 'absent';
            const present = status.kind === 'present';

            result.push({
                kind: status.kind,
                workerId: worker.id,
                name: worker.full_name,
                photoVersion: worker.photo_version ?? null,
                role: worker.specialization,
                specOrder: worker.spec_order ?? UNORDERED_SPEC,
                employmentKind: worker.employment_kind ?? null,
                employedSince: worker.employed_since ?? null,
                statusLabel: absent
                    ? (status.reason?.label ?? 'Прогул')
                    : present
                      ? formatTime(status.hours, status.minutes)
                      : // «Без відмітки» reads as an omission. For management
                        // it is the normal state of every single day, and
                        // labelling it as a gap put six permanent question
                        // marks at the top of the calendar.
                        worker.is_management
                        ? 'Не потребує відмітки'
                        : 'Без відмітки',
                // «neutral», not a colour: an unmarked person is not a state
                // anyone has to react to yet, and painting them would put a
                // fourth colour on a card that means «nobody has said».
                statusTone: absent
                    ? (status.reason?.tone ?? 'danger')
                    : present
                      ? 'success'
                      : 'neutral',
                reasonId: absent ? (status.reason?.id ?? 'truancy') : null,
                foreman: status.foreman ?? '',
                markedClock: formatMarkClock(status.markedAt),
                isPreliminary: status.isPreliminary,
                canEditSpec: canManageRank(rank, rankOf(worker.role_rank, worker.system_role)),
            });
        }

        // «Посада → прізвище → id», and nothing about the day. Sorting the
        // unmarked to the top made a row jump the instant the HR manager
        // decided about it, on the very screen where she decides about
        // everybody in turn. `statusFilter` above is how she isolates them.
        return result.sort((a, b) =>
            compareWorkers(
                { spec_order: a.specOrder, full_name: a.name, id: a.workerId },
                { spec_order: b.specOrder, full_name: b.name, id: b.workerId },
            ),
        );
    }, [workers, attendanceById, viewerRole, viewerRank, attDate, viewerCode]);

    // From `roster` and not from `visible`: closing a filter while the modal is
    // open must not close the modal underneath it.
    const dayPerson = roster.find((p) => p.workerId === dayOf) ?? null;

    const visible = useMemo(() => {
        let result = roster;

        if (statusFilter !== 'all') {
            // Through the shared helper, never a local re-derivation: the roster
            // and this calendar once disagreed about what an unmarked person is,
            // and the disagreement was visible to the director.
            result = result.filter((p) =>
                matchesStatusFilter(
                    resolveAttendanceStatus(attendanceById.get(p.workerId)),
                    statusFilter,
                ),
            );
        }
        if (selectedSpec) {
            result = result.filter((p) => normalizeRoleKey(p.role) === selectedSpec);
        }
        if (employmentFilter) {
            result = result.filter((p) => p.employmentKind === employmentFilter);
        }
        if (searchQuery) {
            const q = searchQuery.toLowerCase();
            result = result.filter((p) => p.name.toLowerCase().includes(q));
        }
        return result;
    }, [roster, statusFilter, selectedSpec, employmentFilter, searchQuery, attendanceById]);

    // Whether to offer the filter at all. Drawn from the data rather than from
    // a permission prop: the column is absent for a viewer the server does not
    // ship it to, and a dropdown that can only ever answer «нікого» is worse
    // than no dropdown.
    const employmentKnown = useMemo(() => roster.some((p) => p.employmentKind !== null), [roster]);

    // «Підсвічувати оформлення» — this account's own answer, and only about the
    // wash behind the cards. The filter above stays whatever it says: reading
    // the board plainly and asking who is unofficial are two different needs.
    const { show_employment_tint: showTint } = useUiSettings();

    // Every counter describes the whole day and stays put whatever is filtered:
    // narrowing to «Присутні» does not make today's sick leave stop existing.
    const stats = useMemo(() => {
        const absentees = roster.filter((p) => p.kind === 'absent');
        const count = (id: AbsenceReasonId) => absentees.filter((a) => a.reasonId === id).length;
        return {
            listed: roster.length,
            present: roster.filter((p) => p.kind === 'present').length,
            absent: absentees.length,
            unmarked: roster.filter((p) => p.kind === 'unmarked').length,
            sick: count('sick'),
            vacation: count('vacation'),
            personal: count('personal'),
            truancy: count('truancy'),
        };
    }, [roster]);

    /**
     * Has anybody said anything at all about this day yet?
     *
     * Before the first shift is handed in, every reason counter is a zero —
     * «Лікарняні 0», «Відпустки 0», «Свій рахунок 0», «Прогули 0» — and each
     * of those zeros reads as a fact about the plant when it is only a fact
     * about the clock. The owner, 26.08.2026:
     * «если там все по нулям тогда просто это не показывать»,
     * «писать что еще никто не сдал явку».
     *
     * Judged on present + absent rather than on a marked-at timestamp: those
     * two are the only kinds a person can be put into deliberately, so their
     * both being empty is exactly «ніхто ще не вирішував».
     */
    const nobodyMarkedYet = stats.listed > 0 && stats.present === 0 && stats.absent === 0;
    // The same rule one step on («Р-27», pass 3): people are marked present
    // and nobody is away. Five reason cards all reading «0» say it in five
    // numbers; one sentence says it once.
    const nobodyAway = !nobodyMarkedYet && stats.absent === 0;

    const uniqueSpecs = useMemo(
        () =>
            Array.from(new Set(roster.map((p) => normalizeRoleKey(p.role)).filter(Boolean))).sort(
                (a, b) => getRoleLabel(a).localeCompare(getRoleLabel(b)),
            ),
        [roster],
    );

    const isNarrowed =
        statusFilter !== 'all' ||
        Boolean(selectedSpec) ||
        Boolean(employmentFilter) ||
        Boolean(searchQuery);
    const resetFilters = () => {
        setStatusFilter('all');
        setSelectedSpec('');
        setEmploymentFilter('');
        setSearchQuery('');
    };

    return (
        <div className="animate-fade-in flex min-w-0 flex-col gap-5">
            <Card padding="md">
                <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between sm:gap-6">
                    <label className="flex min-w-0 flex-col gap-2">
                        <span className="flex items-center gap-2 text-sm font-semibold text-ink">
                            <CalendarDays size={16} aria-hidden="true" />
                            Явка за день
                        </span>
                        <input
                            type="date"
                            value={attDate}
                            onChange={(e) => setAttDate(e.target.value)}
                            className="min-w-0 max-w-full rounded-lg border border-line-strong bg-surface-raised/50 px-4 py-3 text-sm font-semibold text-ink shadow-sm outline-none transition-colors focus:border-accent"
                        />
                    </label>
                    {canDownload && (
                        <Button
                            variant="secondary"
                            onClick={() => download.mutate()}
                            isLoading={download.isPending}
                        >
                            <FileSpreadsheet size={16} aria-hidden="true" />
                            Вивантажити явку
                        </Button>
                    )}
                </div>
            </Card>

            {/* StatCard's tone set is default/success/danger — the old info
                («Лікарняні») and accent («Свій рахунок») values render default;
                the reason Badge on each card still carries the tone. Every card
                here is a filter: a figure nobody could open was the original
                complaint about the counters above the roster. */}
            {nobodyMarkedYet && (
                <div
                    role="status"
                    className="rounded-lg border border-line bg-surface-raised px-4 py-3 text-sm text-ink-muted"
                >
                    <span className="font-semibold text-ink">Ще ніхто не здав явку</span> за{' '}
                    {formatStartDate(attDate)}. Щойно бригадир здасть зміну, тут зʼявляться
                    присутні, лікарняні, відпустки та прогули.
                </div>
            )}

            <div className="grid grid-cols-2 gap-3 md:gap-4 md:[grid-template-columns:repeat(auto-fit,minmax(160px,1fr))]">
                <StatCard
                    label="За списком"
                    value={stats.listed}
                    onClick={() => setStatusFilter('all')}
                    ariaLabel="Показати весь штат"
                />
                <StatCard
                    label="Без відмітки"
                    value={stats.unmarked}
                    // Not red before the first shift is in: at 08:00 an
                    // unmarked plant is the normal state of the world, and a
                    // warning that is on every morning is one nobody reads.
                    tone={stats.unmarked > 0 && !nobodyMarkedYet ? 'danger' : 'default'}
                    onClick={() => setStatusFilter('unmarked')}
                    ariaLabel="Показати тих, кого ніхто не відмітив"
                />
            </div>

            {/* The reason counters exist only once there are reasons. See
                nobodyMarkedYet. */}
            {!nobodyMarkedYet && (
                <div className="grid grid-cols-2 gap-3 md:gap-4 md:[grid-template-columns:repeat(auto-fit,minmax(160px,1fr))]">
                    <StatCard
                        label="Присутні"
                        value={stats.present}
                        tone="success"
                        onClick={() => setStatusFilter('present')}
                        ariaLabel="Показати присутніх"
                    />
                    {nobodyAway ? (
                        <p
                            role="status"
                            className="col-span-full flex items-center rounded-lg border border-line bg-surface-raised px-4 py-3 text-sm text-ink-muted md:col-span-1"
                        >
                            Відсутніх за {formatStartDate(attDate)} немає: ні лікарняних, ні
                            відпусток, ні прогулів.
                        </p>
                    ) : (
                        <>
                            <StatCard
                                label="Всього відсутніх"
                                value={stats.absent}
                                onClick={() => setStatusFilter('absent')}
                                ariaLabel="Показати відсутніх"
                            />
                            <StatCard
                                label="Лікарняні"
                                value={stats.sick}
                                onClick={() => setStatusFilter('sick')}
                                ariaLabel="Показати лікарняні"
                            />
                            <StatCard
                                label="Відпустки"
                                value={stats.vacation}
                                tone="success"
                                onClick={() => setStatusFilter('vacation')}
                                ariaLabel="Показати відпустки"
                            />
                            <StatCard
                                label="Свій рахунок"
                                value={stats.personal}
                                onClick={() => setStatusFilter('personal')}
                                ariaLabel="Показати відгули"
                            />
                            <StatCard
                                label="Прогули"
                                value={stats.truancy}
                                tone={stats.truancy > 0 ? 'danger' : 'default'}
                                onClick={() => setStatusFilter('truancy')}
                                ariaLabel="Показати прогули"
                            />
                        </>
                    )}
                </div>
            )}

            <Card padding="md" className="min-w-0">
                <div className="mb-5 flex flex-wrap items-center justify-between gap-4">
                    <h2 className="m-0 flex items-center gap-2 text-lg font-semibold tracking-tight text-ink">
                        <CalendarDays size={16} aria-hidden="true" />
                        Календар явки
                        {/* Both numbers, always. Nothing on screen used to tell
                            «половина не показується» from «відфільтрована» —
                            the same complaint the roster's header answers
                            this way. */}
                        <span className="rounded-full bg-surface-raised px-2 py-0.5 text-sm font-semibold text-ink-muted">
                            {visible.length} з {stats.listed}
                        </span>
                        {isNarrowed && (
                            <span className="text-sm font-semibold text-warning">
                                фільтр увімкнено
                            </span>
                        )}
                    </h2>
                    {/* `w-full` on the search box made it claim the whole
                        flex line at every width, so it sat on top of the
                        «Всі посади» select at the sizes where both nearly fit (owner's
                        screenshot, 27.08.2026). The three controls now size
                        themselves and wrap as a unit. */}
                    <div className="flex w-full flex-wrap items-center gap-3 sm:w-auto">
                        {isNarrowed && (
                            <Button variant="secondary" size="sm" onClick={resetFilters}>
                                Показати всіх
                            </Button>
                        )}
                        <select
                            aria-label="Посада"
                            value={selectedSpec}
                            onChange={(e) => setSelectedSpec(e.target.value)}
                            className="min-h-11 min-w-0 flex-1 cursor-pointer appearance-none rounded-lg border border-line-strong bg-surface-raised/50 px-3 py-2 text-sm font-semibold text-ink shadow-sm outline-none transition-colors focus:border-accent sm:flex-none md:min-h-0"
                        >
                            <option value="">Всі посади</option>
                            {uniqueSpecs.map((s) => (
                                <option key={s} value={s}>
                                    {getRoleLabel(s)}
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
                                className="min-h-11 min-w-0 flex-1 cursor-pointer appearance-none rounded-lg border border-line-strong bg-surface-raised/50 px-3 py-2 text-sm font-semibold text-ink shadow-sm outline-none transition-colors focus:border-accent sm:flex-none md:min-h-0"
                            >
                                <option value="">Будь-яке оформлення</option>
                                <option value="official">Офіційно</option>
                                <option value="unofficial">Неофіційно</option>
                                <option value="trainee">Стажер</option>
                            </select>
                        )}
                        <div className="w-full sm:w-[240px]">
                            <Input
                                type="search"
                                inputSize="sm"
                                aria-label="Пошук за прізвищем"
                                placeholder="Пошук…"
                                value={searchQuery}
                                onChange={(e) => setSearchQuery(e.target.value)}
                            />
                        </div>
                    </div>
                </div>

                {/* The three states, then the four reasons that refine
                    «Відсутні» — the same row the roster carries, from the same
                    dictionary. Two copies of this list drifted once already. */}
                <div
                    role="group"
                    aria-label="Кого показувати"
                    className="mb-5 flex flex-wrap items-center gap-2"
                >
                    {ROSTER_STATE_FILTERS.map((f) => (
                        <button
                            key={f.id}
                            type="button"
                            onClick={() => setStatusFilter(f.id)}
                            aria-pressed={statusFilter === f.id}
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

                {/* Without this the counters look wrong rather than early: a
                    day that has not been submitted yet is legitimately empty. */}
                {showDrafts && (
                    <p className="mb-5 text-sm text-accent-text">
                        Показано разом із чернетками — бригади ще можуть змінити ці відмітки.
                    </p>
                )}

                {/* Above the grid and outside every filter — see ConflictBand.
                    Always the day modal, on today as much as on a closed date.
                    A conflict IS the question the day modal answers, and that
                    modal is readable by anybody the ladder would refuse the
                    card to: its footer offers the card only to a viewer who
                    may actually open it. The cards below choose by date
                    because they are opened to change a post, which is a
                    different errand. */}
                <ConflictBand liveAttendance={liveAttendance} onSelect={setDayOf} />

                {/* No scrollbar-hide here. The class removes the scrollbar
                    outright, so a list capped at 65vh looked like the whole
                    list — «простір виділяється, а карток не видно» (owner
                    report, 19.08.2026). The count above says how many there
                    are; the scrollbar says there are more below. */}
                {/* 240, not 220: «Не потребує відмітки» is the widest line a
                    card must hold, and at 220 it truncated. */}
                <div className="-m-2 grid max-h-[65vh] grid-cols-1 gap-3 overflow-y-auto p-2 md:gap-4 md:[grid-template-columns:repeat(auto-fill,minmax(240px,1fr))]">
                    {visible.length === 0 ? (
                        <div className="col-span-full">
                            <EmptyState
                                title={
                                    stats.listed === 0
                                        ? 'У списку нікого немає'
                                        : 'Ніхто не підходить під фільтр'
                                }
                                description={
                                    stats.listed === 0
                                        ? 'Штат порожній — додайте працівників у «Штат».'
                                        : 'Спробуйте «Всі» або очистіть пошук.'
                                }
                            />
                        </div>
                    ) : (
                        // Keyed by worker id, not by name: two people share a
                        // name often enough that ix_workers_full_name_lower is
                        // deliberately not unique, and a duplicate React key
                        // drops one of the two cards.
                        visible.map((person) => {
                            // Whether the whole card opens something. It decides
                            // one thing here and one thing at the bottom of this
                            // block, and the two must agree: a face that opens
                            // its own picture is a button, and a button inside
                            // a button is markup the keyboard cannot resolve.
                            const cardIsButton = person.canEditSpec || isPastDay;
                            const card = (
                                <Card
                                    surface="raised"
                                    padding="sm"
                                    interactive={person.canEditSpec}
                                    // Only the border STYLE, never a second
                                    // `border-*` colour: Card already sets one, and
                                    // two utilities for the same property leave the
                                    // winner to stylesheet order.
                                    className={`relative isolate flex h-full min-h-[110px] min-w-0 flex-col overflow-hidden ${person.kind === 'unmarked' ? 'border-dashed' : ''}`}
                                >
                                    {/* The employment wash, as its own layer
                                        rather than a `bg-*` in the className
                                        above: Card already sets
                                        `bg-surface-raised`, and a second
                                        background utility on the same element
                                        is the border problem again. `isolate`
                                        on the card is what makes `-z-10` mean
                                        «behind the content» — without a
                                        stacking context the layer would sink
                                        behind the card's own background and
                                        disappear. */}
                                    {showTint && person.employmentKind && (
                                        <span
                                            aria-hidden="true"
                                            className={`pointer-events-none absolute inset-0 -z-10 ${EMPLOYMENT_TINT[person.employmentKind]}`}
                                        />
                                    )}
                                    {/* The status lives on its own line at every
                                        width. It used to sit beside the name from
                                        `sm` up, but `sm` measures the viewport
                                        while the card lives in a 240px-minimum
                                        track: at 1280px «Не потребує відмітки»
                                        pushed every name back to «Керівник…» —
                                        the one thing on the card the reader came
                                        for (1280px pass, batch «Г6»). */}
                                    <div className="mb-3 flex w-full min-w-0 flex-col gap-2">
                                        <span className="flex min-w-0 flex-1 items-center gap-2">
                                            <Avatar
                                                name={person.name}
                                                src={workerPhotoUrl(
                                                    person.workerId,
                                                    'thumb',
                                                    person.photoVersion,
                                                )}
                                                // Only where the card itself is
                                                // not a button — see
                                                // `cardIsButton` above.
                                                {...(cardIsButton
                                                    ? {}
                                                    : {
                                                          fullSrc: workerPhotoUrl(
                                                              person.workerId,
                                                              'full',
                                                              person.photoVersion,
                                                          ),
                                                      })}
                                                size="sm"
                                            />
                                            <span className="min-w-0 flex-1 truncate text-base font-semibold leading-tight text-ink">
                                                {person.name}
                                            </span>
                                        </span>
                                        <Badge
                                            tone={person.statusTone}
                                            size="sm"
                                            // On its own line the label no longer
                                            // competes with the name; max-w-full +
                                            // truncate only guard a track narrower
                                            // than the longest label.
                                            className="max-w-full shrink-0 self-start truncate"
                                        >
                                            {person.statusLabel}
                                        </Badge>
                                    </div>
                                    <div className="mt-auto flex w-full min-w-0 flex-col gap-1 overflow-hidden">
                                        <span className="flex w-full min-w-0 items-center gap-1 overline">
                                            <span className="truncate">
                                                {getRoleLabel(person.role)}
                                            </span>
                                            {person.canEditSpec && (
                                                <Pencil
                                                    size={12}
                                                    className="shrink-0 text-ink-subtle"
                                                    aria-hidden="true"
                                                />
                                            )}
                                        </span>
                                        {/* «Ніхто», not a blank line: an unmarked
                                            person is a fact about the day, and the
                                            card has to say it out loud. */}
                                        <span className="block w-full truncate text-[0.7rem] text-ink-subtle">
                                            Відмітив:{' '}
                                            <span className="text-ink">
                                                {person.foreman
                                                    ? shortenName(person.foreman)
                                                    : 'Ніхто'}
                                            </span>
                                            {/* The hour is dropped, not faked, for
                                                marks made before the column
                                                existed — see e4a9c7b2f651. */}
                                            {person.markedClock && (
                                                <span className="ml-1">· {person.markedClock}</span>
                                            )}
                                            {person.isPreliminary && (
                                                <span className="ml-1 text-accent-text">
                                                    · попередньо
                                                </span>
                                            )}
                                        </span>
                                        {/* Only when it is known, and it is
                                            known only to the office: a foreman
                                            never receives the column, so his
                                            calendar keeps the three lines it
                                            has always had. */}
                                        {person.employedSince && (
                                            <span className="block w-full truncate text-[0.7rem] text-ink-subtle">
                                                Працює з{' '}
                                                <span className="text-ink">
                                                    {formatFullDate(person.employedSince)}
                                                </span>
                                            </span>
                                        )}
                                    </div>
                                </Card>
                            );

                            // A real <button>, not a <div onClick>: the card
                            // opens something, so it has to be reachable with
                            // Tab and fired with Enter.
                            //
                            // On a past date EVERY card is a button, including
                            // the ones the ladder puts out of reach: reading
                            // who marked somebody is not editing them, and the
                            // day modal offers «Відкрити картку» only to a
                            // viewer who may actually open it. On today only
                            // the editable ones are, exactly as before —
                            // otherwise the click would be a button the
                            // backend answers with a 403.
                            return cardIsButton ? (
                                <button
                                    key={person.workerId}
                                    type="button"
                                    onClick={() =>
                                        isPastDay
                                            ? setDayOf(person.workerId)
                                            : setEditingId(person.workerId)
                                    }
                                    aria-label={
                                        isPastDay
                                            ? `Явка за день: ${person.name}`
                                            : `Картка працівника: ${person.name}`
                                    }
                                    className="min-w-0 cursor-pointer rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                                >
                                    {card}
                                </button>
                            ) : (
                                <div key={person.workerId} className="min-w-0">
                                    {card}
                                </div>
                            );
                        })
                    )}
                </div>
            </Card>

            {dayPerson && (
                <DayMarksModal
                    name={dayPerson.name}
                    isoDate={attDate}
                    marks={attendanceById.get(dayPerson.workerId)?.marks ?? []}
                    {...(dayPerson.canEditSpec
                        ? {
                              onOpenCard: () => {
                                  setDayOf(null);
                                  setEditingId(dayPerson.workerId);
                              },
                          }
                        : {})}
                    onClose={() => setDayOf(null)}
                />
            )}
        </div>
    );
}
