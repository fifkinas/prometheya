import { useState, useMemo, useCallback, lazy, Suspense } from 'react';
import { useMutation } from '@tanstack/react-query';

// recharts is ~96 KiB of the director chunk and none of it is needed to paint
// the metrics or the worker cards. Loading it separately lets the dashboard
// shell appear first; the chart drops into a box whose height is already fixed.
const PhasesChart = lazy(() => import('@/TabletApp/components/director/widgets/PhasesChart'));
import WorkerDossierModal from '@/TabletApp/components/director/WorkerDossierModal';
import {
    ROLE_PRIORITY,
    normalizeRoleKey,
    getRoleLabel,
    shortenName,
    formatTime,
} from '@/TabletApp/components/director/director.utils';
import { directorApi, type LiveAttendanceRow } from '@/api/director.api';
import type { StaffMember } from '@/api/admin.api';
import type { DashboardData } from '@/TabletApp/components/director/useDirectorData';
import { useConfirm, useToast } from '@/components/ui';

// Imports of the new widgets
import StatsRow from '@/TabletApp/components/director/widgets/StatsRow';
import LiveShiftsPanel from '@/TabletApp/components/director/widgets/LiveShiftsPanel';

interface MainTabProps {
    data: DashboardData;
    loadData: () => void;
    attDate: string;
    setAttDate: (date: string) => void;
    rateHigh: number;
    setRateHigh: (rate: number) => void;
    rateLow: number;
    setRateLow: (rate: number) => void;
}

const ABSENCE_FILTERS = [
    {
        id: 'sick',
        label: 'Лікарняний',
        color: 'text-info',
        bg: 'bg-info/10',
        border: 'border-info/30',
    },
    {
        id: 'vacation',
        label: 'Відпустка',
        color: 'text-success',
        bg: 'bg-success/10',
        border: 'border-success/30',
    },
    {
        id: 'personal',
        label: 'Відгул',
        color: 'text-accent-text',
        bg: 'bg-accent/10',
        border: 'border-accent/30',
    },
    {
        id: 'truancy',
        label: 'Прогул',
        color: 'text-danger',
        bg: 'bg-danger/15',
        border: 'border-danger/30',
    },
];

export default function MainTab({
    data,
    loadData,
    attDate,
    setAttDate,
    rateHigh,
    setRateHigh,
    rateLow,
    setRateLow,
}: MainTabProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const { liveShifts, analytics, liveAttendance, workers, phasesData } = data;

    const [searchQuery, setSearchQuery] = useState('');
    const [selectedSpec, setSelectedSpec] = useState<string>('');
    const [activeAbsenceFilter, setActiveAbsenceFilter] = useState<string | null>(null);

    const [selectedWorker, setSelectedWorker] = useState<StaffMember | null>(null);
    const [broadcastText, setBroadcastText] = useState('');
    const [editRates, setEditRates] = useState(false);
    const [tempRateHigh, setTempRateHigh] = useState(rateHigh);
    const [tempRateLow, setTempRateLow] = useState(rateLow);

    const stealthWorkers = useMemo(() => workers.filter((w) => w.is_hidden), [workers]);

    const stealthIds = useMemo(() => new Set(stealthWorkers.map((w) => w.id)), [stealthWorkers]);
    const visibleLiveShifts = useMemo(
        () => liveShifts.filter((s) => !stealthIds.has(s.foreman_id)),
        [liveShifts, stealthIds],
    );

    /**
     * Attendance indexed by name — the single change that matters here.
     *
     * Five separate places did `liveAttendance.find(...)` per worker: the
     * absence filter, the conflict flag, the "already marked" flag, the sort
     * comparator, and the badge on every card. Inside a comparator that is a
     * linear scan per comparison, so sorting the roster cost O(n² log n) — and
     * it ran again on every render, meaning on every keystroke in the search
     * box and on every dashboard refresh, with the whole factory in the list.
     */
    const attendanceByName = useMemo(() => {
        const map = new Map<string, LiveAttendanceRow>();
        for (const row of liveAttendance) map.set(row.worker_name, row);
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
                    const record = attendanceByName.get(w.full_name);
                    const latestMark = record?.marks[0];
                    if (!latestMark || latestMark.is_present) return false;
                    const actualReason = latestMark.absence_reason || 'truancy';
                    return actualReason === activeAbsenceFilter;
                });
            }
            return res;
        },
        [searchQuery, selectedSpec, activeAbsenceFilter, attendanceByName],
    );

    const sortWorkers = useCallback(
        (a: StaffMember, b: StaffMember) => {
            const recordA = attendanceByName.get(a.full_name);
            const recordB = attendanceByName.get(b.full_name);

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
        [attendanceByName],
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

    const getAttendanceStatus = (workerName: string) => {
        const record = attendanceByName.get(workerName);
        if (!record || record.marks.length === 0)
            return {
                badge: (
                    <span className="px-3 py-1.5 text-[11px] font-black uppercase tracking-wider rounded-lg border border-line-strong bg-surface-hover text-ink-muted">
                        НЕ ПОЧИНАВ
                    </span>
                ),
                marker: null,
            };

        const mark = record.marks[0];
        if (!mark)
            return {
                badge: (
                    <span className="px-3 py-1.5 text-[11px] font-black uppercase tracking-wider rounded-lg border border-line-strong bg-surface-hover text-ink-muted">
                        НЕ ПОЧИНАВ
                    </span>
                ),
                marker: null,
            };
        const displayHours = mark.live_hours !== undefined ? mark.live_hours : mark.hours;
        const displayMinutes = mark.live_minutes !== undefined ? mark.live_minutes : mark.minutes;
        const isStandard = mark.hours >= 9;

        if (!mark.is_present) {
            const reasonKey = mark.absence_reason || 'truancy';
            const reasonData = ABSENCE_FILTERS.find((f) => f.id === reasonKey);
            let labelText = reasonData ? reasonData.label : 'Прогул';
            if (labelText.includes('сві')) labelText = 'Відгул';

            return {
                badge: (
                    <span
                        className={`px-3 py-1.5 text-[11px] font-black uppercase tracking-wider rounded-lg border ${reasonData?.border} ${reasonData?.bg} ${reasonData?.color}`}
                    >
                        {labelText}
                    </span>
                ),
                marker: mark.foreman,
            };
        }

        return {
            badge: (
                <span
                    className={`px-3 py-1.5 text-[12px] font-black uppercase tracking-wider rounded-lg border ${isStandard ? 'border-success/50 bg-success/10 text-success' : 'border-accent/50 bg-accent/10 text-accent-text'}`}
                >
                    {formatTime(displayHours, displayMinutes)}
                </span>
            ),
            marker: mark.foreman,
        };
    };

    const broadcastMutation = useMutation({
        mutationFn: (target: 'telegram' | 'audio') => directorApi.broadcast(broadcastText, target),
        onSuccess: () => {
            toast.success('Повідомлення надіслано');
            setBroadcastText('');
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Збій мережі — повідомлення не надіслано', 6000),
    });
    const isBroadcasting = broadcastMutation.isPending;

    const handleBroadcast = async (target: 'telegram' | 'audio') => {
        if (!broadcastText.trim()) {
            toast.warning('Текст не може бути порожнім');
            return;
        }
        // The broadcast goes to EVERY phone in the shop -- confirmation is mandatory here.
        const ok = await confirm({
            title: 'Надіслати повідомлення всьому цеху?',
            message: broadcastText,
            confirmLabel: 'Надіслати',
        });
        if (!ok) return;
        broadcastMutation.mutate(target);
    };

    return (
        <div className="flex flex-col gap-8 animate-fade-in pb-12">
            {selectedWorker && (
                <WorkerDossierModal
                    worker={selectedWorker}
                    onClose={() => setSelectedWorker(null)}
                    loadData={loadData}
                    liveAttendance={liveAttendance}
                    liveShifts={liveShifts}
                />
            )}

            {/* Extracted widget */}
            <StatsRow analytics={analytics} />

            <div className="bg-surface border border-surface-raised rounded-[32px] p-8 shadow-lg">
                <h2 className="text-xl font-black text-accent-text uppercase tracking-widest mb-8">
                    📈 Динаміка по фазах (Сьогодні)
                </h2>
                {/* Fixed height, so the lazily-loaded chart lands in a box that
                    already exists and nothing below it moves. */}
                <div className="w-full h-[280px]">
                    <Suspense
                        fallback={
                            <div className="h-full w-full animate-pulse rounded-2xl bg-surface-hover" />
                        }
                    >
                        <PhasesChart data={phasesData} />
                    </Suspense>
                </div>
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
                {/* Extracted widget */}
                <LiveShiftsPanel visibleLiveShifts={visibleLiveShifts} />

                <div className="bg-surface border border-surface-raised rounded-[32px] p-8 shadow-lg flex flex-col max-h-[450px]">
                    <h2 className="text-lg font-black text-ink uppercase tracking-widest mb-6 pb-4 border-b border-surface-raised">
                        🖨 Матриця Друку
                    </h2>
                    <div className="flex flex-col gap-4 overflow-y-auto pr-2 scrollbar-hide">
                        {analytics?.print_matrix && analytics.print_matrix.length > 0 ? (
                            analytics.print_matrix.map((item) => (
                                <div
                                    key={item.author}
                                    className="bg-surface-raised/40 p-5 rounded-[24px] border border-line-strong"
                                >
                                    <div className="flex justify-between items-center mb-4 pb-4 border-b border-line-strong/50">
                                        <span className="font-black text-info uppercase tracking-widest text-[16px]">
                                            {shortenName(item.author)}
                                        </span>
                                        <span className="text-accent-text font-black text-xl">
                                            {item.total_by_author}{' '}
                                            <span className="text-[13px] text-ink-muted">шт.</span>
                                        </span>
                                    </div>
                                    <div className="flex flex-col gap-2">
                                        {item.printed_for.map((t) => (
                                            <div
                                                key={t.target}
                                                className="flex justify-between text-[14px] font-bold text-ink-muted pl-3 border-l-2 border-line-strong"
                                            >
                                                <span className="truncate pr-3">
                                                    ↳ для {shortenName(t.target)}
                                                </span>
                                                <span className="text-ink font-black shrink-0">
                                                    {t.amount}
                                                </span>
                                            </div>
                                        ))}
                                    </div>
                                </div>
                            ))
                        ) : (
                            <div className="text-center text-ink-subtle py-8 font-black uppercase tracking-widest">
                                Друків сьогодні не було
                            </div>
                        )}
                    </div>
                </div>
            </div>

            <div className="bg-surface border border-surface-raised rounded-[32px] p-8 shadow-lg">
                <div className="flex flex-col xl:flex-row justify-between items-start xl:items-center mb-8 gap-5 border-b border-surface-raised pb-6">
                    <h2 className="text-xl font-black text-ink uppercase tracking-widest m-0 shrink-0">
                        👥 Персонал та Явка
                    </h2>
                    <div className="flex flex-wrap items-center gap-3 w-full xl:w-auto">
                        <input
                            type="date"
                            value={attDate}
                            onChange={(e) => setAttDate(e.target.value)}
                            className="px-4 py-3 rounded-2xl bg-surface-raised/50 text-ink border border-line-strong outline-none focus:border-accent text-[15px] font-bold transition-colors shadow-sm"
                        />
                        <select
                            value={selectedSpec}
                            onChange={(e) => setSelectedSpec(e.target.value)}
                            className="px-4 py-3 rounded-2xl bg-surface-raised/50 text-ink border border-line-strong outline-none focus:border-accent text-[15px] font-bold transition-colors appearance-none cursor-pointer shadow-sm"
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
                            className="flex-1 min-w-[200px] px-4 py-3 rounded-2xl bg-surface-raised/50 text-ink border border-line-strong outline-none focus:border-accent text-[15px] font-bold transition-colors shadow-sm"
                        />
                    </div>
                </div>

                <div className="flex flex-wrap gap-2.5 mb-8 p-2.5 bg-surface-raised/30 rounded-[20px] border border-line-strong/50">
                    <button
                        onClick={() => setActiveAbsenceFilter(null)}
                        className={`px-5 py-2.5 rounded-[14px] text-[13px] font-black uppercase tracking-wider transition-colors ${activeAbsenceFilter === null ? 'bg-line-strong text-ink shadow-md' : 'bg-transparent text-ink-muted hover:text-ink hover:bg-line-strong'}`}
                    >
                        Всі відсутні
                    </button>
                    {ABSENCE_FILTERS.map((f) => (
                        <button
                            key={f.id}
                            onClick={() => setActiveAbsenceFilter(f.id)}
                            className={`px-5 py-2.5 rounded-[14px] text-[13px] font-black uppercase tracking-wider transition-colors border ${activeAbsenceFilter === f.id ? `${f.bg} ${f.color} ${f.border} shadow-md` : 'border-transparent text-ink-muted bg-transparent hover:text-ink hover:bg-line-strong/50'}`}
                        >
                            {f.label}
                        </button>
                    ))}
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                    {filteredActiveWorkers.length === 0 ? (
                        <div className="col-span-full text-ink-subtle text-center p-10 font-black text-sm uppercase tracking-widest">
                            Співробітників не знайдено
                        </div>
                    ) : (
                        filteredActiveWorkers.map((w) => {
                            const { badge, marker } = getAttendanceStatus(w.full_name);
                            const record = attendanceByName.get(w.full_name);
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
                                    onClick={() => setSelectedWorker(w)}
                                    aria-label={`Відкрити досьє: ${w.full_name}`}
                                    className={`flex cursor-pointer flex-col rounded-[24px] border p-5 text-left transition-all hover:-translate-y-1 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${hasConflict ? 'border-danger/30 bg-danger/15 shadow-[0_0_20px_rgba(239,68,68,0.2)]' : 'border-line-strong bg-surface-raised/40 shadow-sm hover:border-accent/50'}`}
                                >
                                    <span className="mb-5 flex w-full items-start justify-between gap-3">
                                        <span className="truncate text-[17px] font-black leading-tight text-ink">
                                            {w.full_name}
                                            {hasConflict && (
                                                <span className="mt-2 block animate-pulse text-[10px] uppercase tracking-widest text-danger">
                                                    ⚠️ Конфлікт даних
                                                </span>
                                            )}
                                        </span>
                                        <span className="shrink-0">{badge}</span>
                                    </span>
                                    <span className="mt-auto flex w-full flex-col gap-1.5">
                                        <span className="truncate text-[12px] font-bold uppercase tracking-widest text-accent-text">
                                            {getRoleLabel(w.specialization)}
                                        </span>
                                        <span
                                            className={`truncate text-[11px] font-bold uppercase tracking-wider text-ink-subtle ${marker ? 'visible' : 'invisible'}`}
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
                        <h3 className="text-xl font-black text-accent-text uppercase tracking-widest mb-6 flex items-center gap-3">
                            🕵️‍♂️ Стелс Відділ
                            <span className="text-[12px] bg-accent/20 border border-accent/30 text-accent-text px-3 py-1 rounded-lg">
                                {filteredStealthWorkers.length}
                            </span>
                        </h3>
                        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 opacity-90 hover:opacity-100 transition-opacity">
                            {filteredStealthWorkers.map((w) => {
                                const { badge } = getAttendanceStatus(w.full_name);
                                const record = attendanceByName.get(w.full_name);
                                const hasConflict = record?.has_conflict || false;

                                return (
                                    <button
                                        key={w.id}
                                        type="button"
                                        onClick={() => setSelectedWorker(w)}
                                        aria-label={`Відкрити досьє: ${w.full_name}`}
                                        className={`flex cursor-pointer flex-col rounded-[24px] border p-5 text-left transition-all hover:-translate-y-1 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${hasConflict ? 'border-danger/30 bg-danger/15' : 'border-accent/40 bg-surface-raised/20 hover:border-accent'}`}
                                    >
                                        <span className="mb-5 flex w-full items-start justify-between gap-3">
                                            <span className="truncate text-[17px] font-black leading-tight text-accent-text">
                                                {w.full_name}
                                                {hasConflict && (
                                                    <span className="mt-2 block animate-pulse text-[10px] uppercase tracking-widest text-danger">
                                                        ⚠️ Конфлікт
                                                    </span>
                                                )}
                                            </span>
                                            <span className="shrink-0">{badge}</span>
                                        </span>
                                        <span className="mt-auto flex w-full flex-col gap-1.5">
                                            <span className="truncate text-[12px] font-bold uppercase tracking-widest text-ink-muted">
                                                {getRoleLabel(w.specialization)}
                                            </span>
                                        </span>
                                    </button>
                                );
                            })}
                        </div>
                    </div>
                )}
            </div>

            <div className="bg-surface border border-surface-raised rounded-[32px] p-8 shadow-lg">
                <div className="flex flex-col md:flex-row justify-between items-start md:items-center mb-6 pb-4 border-b border-surface-raised gap-4">
                    <h2 className="text-xl font-black text-ink uppercase tracking-widest m-0">
                        💰 Ставки Зарплати
                    </h2>
                    {!editRates ? (
                        <button
                            className="bg-surface-raised hover:bg-line-strong text-ink text-[13px] font-black uppercase tracking-widest px-6 py-3 rounded-xl transition-colors shadow-sm"
                            onClick={() => setEditRates(true)}
                        >
                            Змінити
                        </button>
                    ) : (
                        <div className="flex gap-3">
                            <button
                                className="bg-success hover:opacity-90 text-on-accent text-[13px] font-black uppercase tracking-widest px-6 py-3 rounded-xl transition-colors shadow-md"
                                onClick={() => {
                                    setRateHigh(tempRateHigh);
                                    setRateLow(tempRateLow);
                                    setEditRates(false);
                                }}
                            >
                                Зберегти
                            </button>
                            <button
                                className="bg-danger/15 hover:bg-danger/15 border border-danger/30 text-danger text-[13px] font-black uppercase tracking-widest px-6 py-3 rounded-xl transition-colors"
                                onClick={() => {
                                    setEditRates(false);
                                    setTempRateHigh(rateHigh);
                                    setTempRateLow(rateLow);
                                }}
                            >
                                Скасувати
                            </button>
                        </div>
                    )}
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
                    <div className="bg-surface-raised/40 p-6 rounded-[24px] border border-accent/50 flex justify-between items-center shadow-inner">
                        <div className="text-accent-text font-black text-[14px] uppercase tracking-widest">
                            Висока ставка{' '}
                            <span className="block text-ink-muted text-[11px] mt-1.5">
                                (Пайка/Сварка)
                            </span>
                        </div>
                        <div className="flex items-end gap-2">
                            {editRates ? (
                                <input
                                    type="number"
                                    className="w-24 text-3xl bg-canvas text-ink border border-accent rounded-xl text-center py-2 outline-none font-black shadow-inner"
                                    value={tempRateHigh}
                                    onChange={(e) => setTempRateHigh(Number(e.target.value))}
                                />
                            ) : (
                                <span className="text-4xl font-black text-ink leading-none">
                                    {rateHigh}
                                </span>
                            )}
                            <span className="text-ink-muted font-bold text-[15px] pb-1">
                                грн/год
                            </span>
                        </div>
                    </div>
                    <div className="bg-surface-raised/40 p-6 rounded-[24px] border border-info/50 flex justify-between items-center shadow-inner">
                        <div className="text-info font-black text-[14px] uppercase tracking-widest">
                            Низька ставка{' '}
                            <span className="block text-ink-muted text-[11px] mt-1.5">(Інші)</span>
                        </div>
                        <div className="flex items-end gap-2">
                            {editRates ? (
                                <input
                                    type="number"
                                    className="w-24 text-3xl bg-canvas text-ink border border-info rounded-xl text-center py-2 outline-none font-black shadow-inner"
                                    value={tempRateLow}
                                    onChange={(e) => setTempRateLow(Number(e.target.value))}
                                />
                            ) : (
                                <span className="text-4xl font-black text-ink leading-none">
                                    {rateLow}
                                </span>
                            )}
                            <span className="text-ink-muted font-bold text-[15px] pb-1">
                                грн/год
                            </span>
                        </div>
                    </div>
                </div>
            </div>

            <div className="bg-surface border border-surface-raised rounded-[32px] p-8 shadow-lg">
                <h2 className="text-[14px] font-black text-ink-muted uppercase tracking-widest m-0 mb-5">
                    📢 Гучномовець цеху / Telegram-розсилка
                </h2>
                <div className="flex flex-col lg:flex-row gap-5 items-stretch lg:items-center">
                    <textarea
                        className="flex-1 h-[60px] px-5 py-4 rounded-2xl bg-surface-raised/50 text-ink border border-line-strong text-[16px] font-medium resize-none outline-none focus:border-accent transition-colors shadow-inner"
                        placeholder="Введіть текст оголошення..."
                        value={broadcastText}
                        onChange={(e) => setBroadcastText(e.target.value)}
                        disabled={isBroadcasting}
                    />
                    <div className="flex gap-3 shrink-0">
                        <button
                            className="flex-1 lg:flex-none bg-info hover:opacity-90 text-white px-6 py-4 rounded-2xl font-black text-[14px] uppercase tracking-widest transition-colors disabled:opacity-50 shadow-md"
                            onClick={() => handleBroadcast('telegram')}
                            disabled={isBroadcasting}
                        >
                            📨 Telegram
                        </button>
                        <button
                            className="flex-1 lg:flex-none bg-accent hover:opacity-90 text-on-accent px-6 py-4 rounded-2xl font-black text-[14px] uppercase tracking-widest transition-colors disabled:opacity-50 shadow-md"
                            onClick={() => handleBroadcast('audio')}
                            disabled={isBroadcasting}
                        >
                            🔊 Колонки
                        </button>
                    </div>
                </div>
            </div>
        </div>
    );
}
