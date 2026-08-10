import { useState, useMemo } from 'react';
import type { TaskType, TimePeriod, WorkLogItem, WorkerInfo } from '@/types';
import { TASK_TYPES } from '@/types';
import { useAuthStore } from '@/store/useAuthStore';
import {
    useWorkersQuery,
    useCurrentShiftQuery,
    useActiveBatteriesQuery,
} from '@/features/foreman/api/foremanQueries';
import {
    useAddWorkLogMutation,
    useDeleteWorkLogMutation,
} from '@/features/foreman/api/foremanMutations';
import WorkLogHistoryModal from '@/TabletApp/components/modals/WorkLogHistoryModal';
import { Button, useConfirm, useToast } from '@/components/ui';

const PERIODS = [
    { id: 'MORNING', label: 'РАНОК' },
    { id: 'AFTERNOON', label: 'ДЕНЬ' },
    { id: 'EVENING', label: 'ВЕЧІР' },
] as const;

const BAT_TAGS = ['УСІ', 'EVE', 'Samsung', 'Molicel'];

/** Output entries collapsed into one row per worker x battery x phase. */
interface AggregatedLog {
    key: string;
    worker_id: number;
    worker_name: string;
    battery_name: string;
    task_type: TaskType;
    total_good: number;
    total_defect: number;
    history: WorkLogItem[];
}
const WORKER_TAGS = ['УСІ', 'ПАЙКА', 'ЗВАРЮВАННЯ', 'ЗБІРКА', 'ІНШІ'];

export default function WorkLogsTab() {
    const toast = useToast();
    const confirm = useConfirm();
    const { workerCode: foremanCode } = useAuthStore();

    // STRICT READS FROM REACT QUERY
    const { data: workersList = [] } = useWorkersQuery(foremanCode || '');
    const { data: shiftData } = useCurrentShiftQuery(foremanCode || '');
    const { data: dbBatteries = [] } = useActiveBatteriesQuery();

    const addWorkLogMut = useAddWorkLogMutation();
    const deleteWorkLogMut = useDeleteWorkLogMutation();

    const currentShiftId = shiftData?.status === 'success' ? shiftData.shift_id : null;
    // Memoised because the `|| []` branch produced a fresh array on every render,
    // which re-ran the aggregation below on every keystroke in the amount field.
    const workLogs = useMemo(
        () => (shiftData?.status === 'success' ? shiftData.work_logs || [] : []),
        [shiftData],
    );
    const safeWorkers = useMemo(
        () => (Array.isArray(workersList) ? workersList : []),
        [workersList],
    );

    // LOCAL UI STATE
    const [activePeriod, setActivePeriod] = useState<TimePeriod>('MORNING');
    const [workerId, setWorkerId] = useState<number | ''>('');
    const [activeWorkerTag, setActiveWorkerTag] = useState<string>('УСІ');
    const [batteryId, setBatteryId] = useState<string>('');
    const [activeBatTag, setActiveBatTag] = useState<string>('УСІ');
    const [taskType, setTaskType] = useState<TaskType | ''>('');
    const [amount, setAmount] = useState<string>('');
    const [selectedAggLog, setSelectedAggLog] = useState<AggregatedLog | null>(null);

    /**
     * Selecting a worker fills in their phase immediately.
     *
     * This was an effect on [workerId, safeWorkers] -- so it also fired every
     * time React Query refreshed the worker list, silently overwriting the
     * phase the foreman had just set by hand. It now happens exactly where it
     * should: at the moment of the tap.
     */
    const selectWorker = (worker: WorkerInfo) => {
        setWorkerId(worker.id);
        const spec = worker.specialization || '';
        if (spec.includes('solderer')) setTaskType('Пайка');
        else if (spec.includes('welder')) setTaskType('Сварка');
        else if (spec.includes('assembler')) setTaskType('Збірка');
    };

    const filteredWorkers = useMemo(() => {
        let res = safeWorkers;
        if (activeWorkerTag !== 'УСІ') {
            const map: Record<string, string> = {
                ПАЙКА: 'solderer',
                ЗВАРЮВАННЯ: 'welder',
                ЗБІРКА: 'assembler',
                ІНШІ: 'handyman',
            };
            const specNeedle = map[activeWorkerTag];
            if (specNeedle) res = res.filter((w) => (w.specialization || '').includes(specNeedle));
        }
        return res;
    }, [safeWorkers, activeWorkerTag]);

    const filteredBatteries = useMemo(() => {
        let res = dbBatteries;
        if (activeBatTag !== 'УСІ') {
            if (activeBatTag === 'Samsung') res = res.filter((b) => b.name.includes('50S'));
            else if (activeBatTag === 'Molicel') res = res.filter((b) => b.name.includes('P42A'));
            else res = res.filter((b) => b.name.includes(activeBatTag));
        }
        return res;
    }, [dbBatteries, activeBatTag]);

    const aggregatedLogs = useMemo(() => {
        if (!workLogs) return [];
        const phaseLogs = workLogs.filter((log) => (log.time_period || 'MORNING') === activePeriod);
        const result: Record<string, AggregatedLog> = {};

        // One pass instead of scanning the whole roster for each entry.
        const workerById = new Map(safeWorkers.map((w) => [w.id, w]));

        phaseLogs.forEach((log) => {
            const key = `${log.worker_id}_${log.battery_name}_${log.task_type}`;
            if (!result[key]) {
                const worker = workerById.get(log.worker_id);
                result[key] = {
                    key,
                    worker_id: log.worker_id,
                    worker_name: worker?.full_name ?? 'Невідомо',
                    battery_name: log.battery_name,
                    task_type: log.task_type,
                    total_good: 0,
                    total_defect: 0,
                    history: [],
                };
            }
            if (log.is_defect) result[key].total_defect += log.amount;
            else result[key].total_good += log.amount;
            result[key].history.push(log);
        });
        return Object.values(result).sort((a, b) => a.worker_name.localeCompare(b.worker_name));
    }, [workLogs, safeWorkers, activePeriod]);

    const handleAdd = () => {
        // alert() was acting as form validation here and blocked the whole tablet
        // until "OK" was pressed -- while it was up, prints and attendance marks were refused.
        if (!workerId || !batteryId || !taskType || !amount || !currentShiftId) {
            toast.warning('Заповніть усі поля');
            return;
        }
        // The battery must travel by NAME: the panel works without production
        // orders, and battery_name is the only identity a work log carries into
        // the reports. The list can refetch between the tap and the submit, so
        // a vanished battery is refused rather than silently sent as "Невідомо".
        const battery = dbBatteries.find((b) => b.id === batteryId);
        if (!battery) {
            toast.warning('Оберіть батарею ще раз');
            setBatteryId('');
            return;
        }
        addWorkLogMut.mutate({
            shiftId: currentShiftId,
            workerId,
            // null, not 0: the panel works by battery name, orders are not
            // chosen here. Zero is a reference to an order that does not exist,
            // which only corrupts reports and breaks the foreign key.
            orderId: null,
            batteryName: battery.name,
            taskType: taskType,
            amount: Number(amount),
            timePeriod: activePeriod,
        });
        setAmount('');
    };

    // The defect goes onto the same worker x battery x phase row the modal was
    // opened from. The modal closes on success: its `history` prop is a snapshot,
    // so leaving it open would show a list without the defect that was just saved.
    const handleAddDefect = (amountStr: string) => {
        const defectAmount = Number(amountStr);
        if (
            !selectedAggLog ||
            !currentShiftId ||
            !Number.isFinite(defectAmount) ||
            defectAmount <= 0
        )
            return;
        addWorkLogMut.mutate(
            {
                shiftId: currentShiftId,
                workerId: selectedAggLog.worker_id,
                orderId: null,
                batteryName: selectedAggLog.battery_name,
                taskType: selectedAggLog.task_type,
                amount: defectAmount,
                timePeriod: activePeriod,
                isDefect: true,
            },
            {
                onSuccess: () => {
                    setSelectedAggLog(null);
                    toast.success('Брак зафіксовано');
                },
                onError: (error: Error) =>
                    toast.error(error.message || 'Не вдалося зберегти брак', 6000),
            },
        );
    };

    const handleDelete = async (logId: number) => {
        const ok = await confirm({
            title: 'Видалити цей запис виробітку?',
            danger: true,
            confirmLabel: 'Видалити',
        });
        if (ok) {
            deleteWorkLogMut.mutate(logId);
            setSelectedAggLog(null);
        }
    };

    const setInputAmount = (val: string) => {
        const num = val.replace(/\D/g, '');
        setAmount(num);
    };

    return (
        <div className="flex flex-col gap-5 w-full animate-fade-in pb-12">
            <WorkLogHistoryModal
                aggLog={selectedAggLog}
                onClose={() => setSelectedAggLog(null)}
                onDelete={handleDelete}
                onAddDefect={handleAddDefect}
                isPending={addWorkLogMut.isPending || deleteWorkLogMut.isPending}
            />

            {/* TIME SWITCH */}
            <div className="grid grid-cols-3 gap-2 bg-surface p-1.5 rounded-2xl border border-surface-hover">
                {PERIODS.map((p) => (
                    <Button
                        key={p.id}
                        variant={activePeriod === p.id ? 'primary' : 'ghost'}
                        onClick={() => setActivePeriod(p.id)}
                        size="md"
                    >
                        {p.label}
                    </Button>
                ))}
            </div>

            <div className="bg-surface p-5 sm:p-8 rounded-[24px] shadow-xl flex flex-col gap-8 border border-surface-hover">
                {/* 1. WORKER */}
                <div className="flex flex-col gap-3">
                    <span className="text-ink-muted font-black uppercase tracking-widest text-xs border-b border-surface-hover pb-2">
                        1. Працівник
                    </span>
                    <div className="grid grid-cols-2 md:grid-cols-5 gap-2">
                        {WORKER_TAGS.map((tag) => (
                            <Button
                                key={tag}
                                size="sm"
                                variant={activeWorkerTag === tag ? 'primary' : 'secondary'}
                                onClick={() => setActiveWorkerTag(tag)}
                            >
                                {tag}
                            </Button>
                        ))}
                    </div>
                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2 mt-2">
                        {filteredWorkers.map((w: WorkerInfo) => (
                            <Button
                                key={w.id}
                                variant={workerId === w.id ? 'success' : 'secondary'}
                                onClick={() => selectWorker(w)}
                                className="h-auto py-3 text-[13px] leading-tight"
                            >
                                {w.full_name}
                            </Button>
                        ))}
                    </div>
                </div>

                {/* 2. BATTERY */}
                <div className="flex flex-col gap-3 pt-2">
                    <span className="text-ink-muted font-black uppercase tracking-widest text-xs border-b border-surface-hover pb-2">
                        2. Батарея
                    </span>
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
                        {BAT_TAGS.map((tag) => (
                            <Button
                                key={tag}
                                size="sm"
                                variant={activeBatTag === tag ? 'primary' : 'secondary'}
                                onClick={() => setActiveBatTag(tag)}
                            >
                                {tag}
                            </Button>
                        ))}
                    </div>
                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2 mt-2">
                        {filteredBatteries.map((b) => (
                            <Button
                                key={b.id}
                                variant={batteryId === b.id ? 'primary' : 'secondary'}
                                onClick={() => setBatteryId(b.id)}
                                className="h-auto py-3 text-[13px] leading-tight"
                            >
                                {b.name}
                            </Button>
                        ))}
                    </div>
                </div>

                {/* 3. QUANTITY AND ACTION */}
                <div className="flex flex-col gap-4 pt-2">
                    <span className="text-ink-muted font-black uppercase tracking-widest text-xs border-b border-surface-hover pb-2">
                        3. Процес та Кількість
                    </span>
                    <div className="grid grid-cols-3 gap-2">
                        {TASK_TYPES.map((t) => (
                            <Button
                                key={t}
                                variant={taskType === t ? 'primary' : 'secondary'}
                                onClick={() => setTaskType(t)}
                                size="lg"
                            >
                                {t}
                            </Button>
                        ))}
                    </div>

                    <div className="flex flex-col sm:flex-row gap-3 w-full mt-2">
                        <div className="flex-1 bg-canvas rounded-[20px] border border-surface-hover overflow-hidden flex items-center">
                            <input
                                type="tel"
                                inputMode="numeric"
                                value={amount}
                                onChange={(e) => setInputAmount(e.target.value)}
                                className="w-full h-[64px] bg-transparent text-center text-4xl font-black text-ink outline-none placeholder:text-ink-muted"
                                placeholder="0"
                            />
                        </div>
                        <Button
                            size="xl"
                            variant="success"
                            onClick={handleAdd}
                            disabled={
                                addWorkLogMut.isPending ||
                                !workerId ||
                                !batteryId ||
                                !taskType ||
                                !amount
                            }
                            isLoading={addWorkLogMut.isPending}
                            className="w-full sm:w-[200px] text-xl h-[64px] rounded-[20px]"
                        >
                            ДОДАТИ
                        </Button>
                    </div>
                </div>
            </div>

            {/* HISTORY */}
            <div className="bg-surface rounded-3xl p-5 sm:p-8 shadow-xl border border-surface-hover">
                <h3 className="text-lg text-ink uppercase font-black tracking-widest border-b border-surface-hover pb-4 mb-5 mt-0">
                    Історія (Сьогодні)
                </h3>
                {aggregatedLogs.length === 0 ? (
                    <div className="text-center py-8 text-ink-subtle font-black uppercase tracking-widest text-sm bg-canvas rounded-2xl border border-dashed border-surface-hover">
                        Пусто
                    </div>
                ) : (
                    <div className="flex flex-col gap-3">
                        {aggregatedLogs.map((aggLog) => (
                            // The row opens the entry history and allows output
                            // to be deleted -- that is an action, so <button>.
                            <button
                                key={aggLog.key}
                                type="button"
                                onClick={() => setSelectedAggLog(aggLog)}
                                aria-label={`Історія записів: ${aggLog.worker_name}, ${aggLog.battery_name}, ${aggLog.task_type}`}
                                className="flex w-full cursor-pointer items-center justify-between rounded-2xl border border-surface-hover bg-canvas p-4 text-left shadow-sm transition-colors hover:border-accent focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent sm:p-5"
                            >
                                <span className="flex min-w-0 flex-col gap-1 pr-3">
                                    <span className="truncate text-base font-black text-ink">
                                        {aggLog.worker_name}
                                    </span>
                                    <span className="truncate text-xs font-bold uppercase text-ink-muted">
                                        <span className="text-accent-text">
                                            {aggLog.battery_name}
                                        </span>{' '}
                                        • {aggLog.task_type}
                                    </span>
                                </span>
                                <span className="shrink-0 rounded-xl bg-success/15 px-4 py-2.5 text-lg font-black text-success">
                                    {aggLog.total_good}
                                </span>
                            </button>
                        ))}
                    </div>
                )}
            </div>
        </div>
    );
}
