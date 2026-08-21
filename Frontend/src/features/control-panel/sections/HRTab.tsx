import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CalendarDays, FileSpreadsheet, Pencil } from 'lucide-react';

import {
    Badge,
    Button,
    Card,
    EmptyState,
    Input,
    Modal,
    Select,
    StatCard,
    useToast,
} from '@/components/ui';
import type { BadgeTone } from '@/components/ui';
import { adminApi } from '@/api/admin.api';
import { directorApi } from '@/api/director.api';
import { staffApi } from '@/api/staff.api';
import { directorKeys, staffKeys } from '@/api/queryKeys';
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
import { SYSTEM_ROLE_RANK, canManageRank, getRoleLabel, normalizeRoleKey } from '@/lib/roles';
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
     * The SYSTEM role of whoever is looking, so the same rank ladder the
     * backend enforces decides which cards offer «Змінити посаду».
     *
     * An HR manager (rank 2) may re-post a worker or a senior and nobody else;
     * a card that offered the button and then answered 403 would be the screen
     * telling her she has a right she does not have.
     */
    viewerRole: string;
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
    /** Raw specialization key — `getRoleLabel` names it at render time. */
    role: string;
    specOrder: number;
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
}: HRTabProps) {
    const { liveAttendance, workers } = data;
    const toast = useToast();
    const queryClient = useQueryClient();
    const [searchQuery, setSearchQuery] = useState('');
    const [selectedSpec, setSelectedSpec] = useState('');
    // «Всі» — the whole roster — is the default the owner asked for. It used to
    // be «Відсутні», which is the question this tab was born for and stopped
    // being the only one it is asked.
    const [statusFilter, setStatusFilter] = useState<RosterStatusFilter>('all');

    // The owner, 20.08.2026: «поменять ему спецификацию прям на заводе».
    // Trainees become solderers on the day it happens, and the person who has
    // to record it is standing in the shop with this screen open.
    const [editingId, setEditingId] = useState<number | null>(null);
    const [draftSpec, setDraftSpec] = useState('');
    const editing = workers.find((w) => w.id === editingId) ?? null;

    const { data: specs = [] } = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: staffApi.getSpecializations,
        staleTime: 1000 * 60 * 60,
        enabled: editingId !== null,
    });

    const saveSpec = useMutation({
        mutationFn: (worker: (typeof workers)[number]) =>
            adminApi.updateWorkerProfile(worker.id, {
                specialization: draftSpec,
                // Carried back unchanged rather than omitted. The endpoint
                // writes rates only for a director and above, so from an HR
                // manager these are ignored — but a DIRECTOR opening this same
                // modal would have the omitted fields default to 0.0 and zero
                // out the person's pay.
                // `?? 0` because the roster no longer carries rates for
                // anyone below full authority — and from them the endpoint
                // ignores these four anyway. A director's roster still has
                // the real values, which is the case that matters here.
                hourly_rate: worker.hourly_rate ?? 0,
                rate_solder: worker.rate_solder ?? 0,
                rate_weld: worker.rate_weld ?? 0,
                rate_assemble: worker.rate_assemble ?? 0,
            }),
        onSuccess: () => {
            setEditingId(null);
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
            toast.success('Посаду змінено');
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося змінити посаду', 6000),
    });

    const openSpecEditor = (person: Person) => {
        setEditingId(person.workerId);
        setDraftSpec(person.role);
    };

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
        const viewerRank = SYSTEM_ROLE_RANK[viewerRole] ?? 0;
        const result: Person[] = [];
        for (const worker of workers) {
            if (worker.is_hidden) continue;

            const status = resolveAttendanceStatus(attendanceById.get(worker.id));
            const absent = status.kind === 'absent';
            const present = status.kind === 'present';

            result.push({
                kind: status.kind,
                workerId: worker.id,
                name: worker.full_name,
                role: worker.specialization,
                specOrder: worker.spec_order ?? 9999,
                statusLabel: absent
                    ? (status.reason?.label ?? 'Прогул')
                    : present
                      ? formatTime(status.hours, status.minutes)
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
                canEditSpec: canManageRank(viewerRank, SYSTEM_ROLE_RANK[worker.system_role] ?? 0),
            });
        }

        // Unmarked first — they are the only rows anyone still has to act on —
        // then the director's own drag-order of «Довідник посад», then the name.
        return result.sort((a, b) => {
            const decidedA = a.kind === 'unmarked' ? 0 : 1;
            const decidedB = b.kind === 'unmarked' ? 0 : 1;
            if (decidedA !== decidedB) return decidedA - decidedB;
            if (a.specOrder !== b.specOrder) return a.specOrder - b.specOrder;
            return a.name.localeCompare(b.name);
        });
    }, [workers, attendanceById, viewerRole]);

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
        if (searchQuery) {
            const q = searchQuery.toLowerCase();
            result = result.filter((p) => p.name.toLowerCase().includes(q));
        }
        return result;
    }, [roster, statusFilter, selectedSpec, searchQuery, attendanceById]);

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

    const uniqueSpecs = useMemo(
        () =>
            Array.from(new Set(roster.map((p) => normalizeRoleKey(p.role)).filter(Boolean))).sort(
                (a, b) => getRoleLabel(a).localeCompare(getRoleLabel(b)),
            ),
        [roster],
    );

    const isNarrowed = statusFilter !== 'all' || Boolean(selectedSpec) || Boolean(searchQuery);
    const resetFilters = () => {
        setStatusFilter('all');
        setSelectedSpec('');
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
            <div className="grid grid-cols-2 gap-3 md:gap-4 md:[grid-template-columns:repeat(auto-fit,minmax(160px,1fr))]">
                <StatCard
                    label="За списком"
                    value={stats.listed}
                    onClick={() => setStatusFilter('all')}
                    ariaLabel="Показати весь штат"
                />
                <StatCard
                    label="Присутні"
                    value={stats.present}
                    tone="success"
                    onClick={() => setStatusFilter('present')}
                    ariaLabel="Показати присутніх"
                />
                <StatCard
                    label="Всього відсутніх"
                    value={stats.absent}
                    onClick={() => setStatusFilter('absent')}
                    ariaLabel="Показати відсутніх"
                />
                <StatCard
                    label="Без відмітки"
                    value={stats.unmarked}
                    tone={stats.unmarked > 0 ? 'danger' : 'default'}
                    onClick={() => setStatusFilter('unmarked')}
                    ariaLabel="Показати тих, кого ніхто не відмітив"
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
            </div>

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
                    <div className="flex flex-wrap items-center gap-3">
                        {isNarrowed && (
                            <Button variant="secondary" size="sm" onClick={resetFilters}>
                                Показати всіх
                            </Button>
                        )}
                        <select
                            aria-label="Посада"
                            value={selectedSpec}
                            onChange={(e) => setSelectedSpec(e.target.value)}
                            className="min-w-0 max-w-full cursor-pointer appearance-none rounded-lg border border-line-strong bg-surface-raised/50 px-3 py-2 text-sm font-semibold text-ink shadow-sm outline-none transition-colors focus:border-accent"
                        >
                            <option value="">Всі посади</option>
                            {uniqueSpecs.map((s) => (
                                <option key={s} value={s}>
                                    {getRoleLabel(s)}
                                </option>
                            ))}
                        </select>
                        <div className="w-full max-w-[300px]">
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
                            className={`rounded-full border px-3 py-1 text-sm font-semibold transition-colors duration-100 ${statusFilter === f.id ? 'border-accent bg-accent/15 text-accent-text' : 'border-transparent text-ink-muted hover:bg-surface-hover hover:text-ink'}`}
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

                {/* Without this the counters look wrong rather than early: a
                    day that has not been submitted yet is legitimately empty. */}
                {showDrafts && (
                    <p className="mb-5 text-sm text-accent-text">
                        Показано разом із чернетками — бригади ще можуть змінити ці відмітки.
                    </p>
                )}

                {/* No scrollbar-hide here. The class removes the scrollbar
                    outright, so a list capped at 65vh looked like the whole
                    list — «простір виділяється, а карток не видно» (owner
                    report, 19.08.2026). The count above says how many there
                    are; the scrollbar says there are more below. */}
                <div className="-m-2 grid max-h-[65vh] grid-cols-1 gap-3 overflow-y-auto p-2 md:gap-4 md:[grid-template-columns:repeat(auto-fill,minmax(220px,1fr))]">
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
                            const card = (
                                <Card
                                    surface="raised"
                                    padding="sm"
                                    interactive={person.canEditSpec}
                                    // Only the border STYLE, never a second
                                    // `border-*` colour: Card already sets one, and
                                    // two utilities for the same property leave the
                                    // winner to stylesheet order.
                                    className={`flex h-full min-h-[110px] min-w-0 flex-col overflow-hidden ${person.kind === 'unmarked' ? 'border-dashed' : ''}`}
                                >
                                    <div className="mb-3 flex w-full min-w-0 flex-nowrap items-start justify-between gap-2">
                                        <span className="min-w-0 flex-1 truncate text-base font-semibold leading-tight text-ink">
                                            {person.name}
                                        </span>
                                        <Badge
                                            tone={person.statusTone}
                                            size="sm"
                                            className="shrink-0"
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
                                    </div>
                                </Card>
                            );

                            // A real <button>, not a <div onClick>: the card
                            // opens the post editor, so it has to be reachable
                            // with Tab and fired with Enter. Management cards
                            // stay inert rather than offering a button the
                            // backend would answer with a 403.
                            return person.canEditSpec ? (
                                <button
                                    key={person.workerId}
                                    type="button"
                                    onClick={() => openSpecEditor(person)}
                                    aria-label={`Змінити посаду: ${person.name}`}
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

            <Modal
                isOpen={editing !== null}
                onClose={() => setEditingId(null)}
                title="Змінити посаду"
                size="sm"
                footer={
                    <Button
                        variant="success"
                        size="lg"
                        className="flex-1"
                        onClick={() => editing && saveSpec.mutate(editing)}
                        isLoading={saveSpec.isPending}
                        disabled={!draftSpec || draftSpec === editing?.specialization}
                    >
                        Зберегти
                    </Button>
                }
            >
                {editing && (
                    <div className="flex flex-col gap-4">
                        <p className="m-0 text-sm text-ink-muted">
                            <b className="text-ink">{editing.full_name}</b> · табельний №{' '}
                            {editing.unique_code} · зараз:{' '}
                            <b className="text-ink">{getRoleLabel(editing.specialization)}</b>
                        </p>
                        {/* No empty option on purpose. The endpoint writes the
                            post unconditionally, so an empty value CLEARS it —
                            «Без посади» is a state to reach deliberately from
                            the full dossier, not by mis-picking a dropdown. */}
                        <Select
                            label="Нова посада"
                            placeholder="Оберіть посаду"
                            value={draftSpec}
                            onChange={(e) => setDraftSpec(e.target.value)}
                            options={specs.map((s) => ({ value: s.value, label: s.label }))}
                        />
                        <p className="m-0 text-xs text-ink-subtle">
                            Змінюється лише посада. Ставки, доступи й табельний номер лишаються як
                            були.
                        </p>
                    </div>
                )}
            </Modal>
        </div>
    );
}
