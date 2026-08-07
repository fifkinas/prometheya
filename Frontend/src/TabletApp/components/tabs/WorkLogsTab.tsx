import { useState, useEffect, useMemo } from 'react';
import type { TaskType } from '@/types';
import { TASK_TYPES } from '@/types';
import { useAuthStore } from '@/store/useAuthStore';
import { useWorkersQuery, useCurrentShiftQuery, useActiveBatteriesQuery } from '@/features/foreman/api/foremanQueries';
import { useAddWorkLogMutation, useDeleteWorkLogMutation } from '@/features/foreman/api/foremanMutations';
import WorkLogHistoryModal from '@/TabletApp/components/modals/WorkLogHistoryModal';
import { Button } from '@/components/ui/Button';

const PERIODS = [
    { id: 'MORNING', label: 'РАНОК' },
    { id: 'AFTERNOON', label: 'ДЕНЬ' },
    { id: 'EVENING', label: 'ВЕЧІР' }
] as const;

const BAT_TAGS = ['УСІ', 'EVE', 'Samsung', 'Molicel'];
const WORKER_TAGS = ['УСІ', 'ПАЙКА', 'ЗВАРЮВАННЯ', 'ЗБІРКА', 'ІНШІ'];

export default function WorkLogsTab() {
    const { workerCode: foremanCode } = useAuthStore();

    // СТРОГЕ ЧИТАННЯ З REACT QUERY
    const { data: workersList = [] } = useWorkersQuery(foremanCode || '');
    const { data: shiftData } = useCurrentShiftQuery(foremanCode || '');
    const { data: dbBatteries = [] } = useActiveBatteriesQuery();

    const addWorkLogMut = useAddWorkLogMutation();
    const deleteWorkLogMut = useDeleteWorkLogMutation();

    const currentShiftId = shiftData?.status === 'success' ? shiftData.shift_id : null;
    const workLogs = shiftData?.status === 'success' ? shiftData.work_logs || [] : [];
    const safeWorkers = useMemo(() => Array.isArray(workersList) ? workersList : [], [workersList]);

    // ЛОКАЛЬНИЙ СТЕЙТ UI
    const [activePeriod, setActivePeriod] = useState<'MORNING' | 'AFTERNOON' | 'EVENING'>('MORNING');
    const [workerId, setWorkerId] = useState<number | ''>('');
    const [activeWorkerTag, setActiveWorkerTag] = useState<string>('УСІ');
    const [batteryId, setBatteryId] = useState<string>('');
    const [activeBatTag, setActiveBatTag] = useState<string>('УСІ');
    const [taskType, setTaskType] = useState<TaskType | ''>('');
    const [amount, setAmount] = useState<string>('');
    const [selectedAggLog, setSelectedAggLog] = useState<any>(null);

    // Авто-визначення типу задачі за спеціалізацією
    useEffect(() => {
        if (workerId) {
            const worker = safeWorkers.find((w: any) => w.id === Number(workerId));
            if (worker) {
                const spec = worker.specialization || '';
                if (spec.includes('solderer')) setTaskType('Пайка');
                else if (spec.includes('welder')) setTaskType('Сварка');
                else if (spec.includes('assembler')) setTaskType('Збірка');
            }
        }
    }, [workerId, safeWorkers]);

    const filteredWorkers = useMemo(() => {
        let res = safeWorkers;
        if (activeWorkerTag !== 'УСІ') {
            const map: Record<string, string> = { 'ПАЙКА': 'solderer', 'ЗВАРЮВАННЯ': 'welder', 'ЗБІРКА': 'assembler', 'ІНШІ': 'handyman' };
            res = res.filter((w: any) => (w.specialization || '').includes(map[activeWorkerTag]));
        }
        return res;
    }, [safeWorkers, activeWorkerTag]);

    const filteredBatteries = useMemo(() => {
        let res = dbBatteries;
        if (activeBatTag !== 'УСІ') {
            if (activeBatTag === 'Samsung') res = res.filter(b => b.name.includes('50S'));
            else if (activeBatTag === 'Molicel') res = res.filter(b => b.name.includes('P42A'));
            else res = res.filter(b => b.name.includes(activeBatTag));
        }
        return res;
    }, [dbBatteries, activeBatTag]);

    const aggregatedLogs = useMemo(() => {
        if (!workLogs) return [];
        const phaseLogs = workLogs.filter((log: any) => (log.time_period || 'MORNING') === activePeriod);
        const result: Record<string, any> = {};

        phaseLogs.forEach((log: any) => {
            const key = `${log.worker_id}_${log.battery_name}_${log.task_type}`;
            if (!result[key]) {
                const worker = safeWorkers.find((w: any) => w.id === log.worker_id) || { id: log.worker_id, full_name: 'Невідомо' };
                result[key] = { key, worker_id: log.worker_id, worker_name: worker.full_name, battery_name: log.battery_name, task_type: log.task_type, total_good: 0, total_defect: 0, history: [] };
            }
            if (log.is_defect) result[key].total_defect += log.amount;
            else result[key].total_good += log.amount;
            result[key].history.push(log);
        });
        return Object.values(result).sort((a: any, b: any) => a.worker_name.localeCompare(b.worker_name));
    }, [workLogs, safeWorkers, activePeriod]);

    const handleAdd = () => {
        if (!workerId || !batteryId || !taskType || !amount || !currentShiftId) return alert('Заповніть всі поля!');
        addWorkLogMut.mutate({
            shiftId: currentShiftId,
            workerId: Number(workerId),
            // null, а не 0: панель працює за назвою батареї, замовлення тут
            // не обирають. Нуль — це посилання на неіснуюче замовлення,
            // яке лише псує звіти й ламає зовнішній ключ.
            orderId: null,
            taskType: taskType as TaskType,
            amount: Number(amount),
            timePeriod: activePeriod
        });
        setAmount('');
    };

    const handleDelete = async (logId: number) => {
        if (window.confirm('Видалити цей запис?')) {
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
                onAddDefect={() => {}}
                isPending={addWorkLogMut.isPending || deleteWorkLogMut.isPending}
            />

            {/* ПЕРЕМИКАЧ ЧАСУ */}
            <div className="grid grid-cols-3 gap-2 bg-[#18181b] p-1.5 rounded-2xl border border-[#27272a]">
                {PERIODS.map(p => (
                    <Button key={p.id} variant={activePeriod === p.id ? 'primary' : 'ghost'} onClick={() => setActivePeriod(p.id as any)} size="md">
                        {p.label}
                    </Button>
                ))}
            </div>

            <div className="bg-[#18181b] p-5 sm:p-8 rounded-[24px] shadow-xl flex flex-col gap-8 border border-[#27272a]">

                {/* 1. ПРАЦІВНИК */}
                <div className="flex flex-col gap-3">
                    <span className="text-[#a1a1aa] font-black uppercase tracking-widest text-xs border-b border-[#27272a] pb-2">1. Працівник</span>
                    <div className="grid grid-cols-2 md:grid-cols-5 gap-2">
                        {WORKER_TAGS.map(tag => (
                            <Button key={tag} size="sm" variant={activeWorkerTag === tag ? 'primary' : 'secondary'} onClick={() => setActiveWorkerTag(tag)}>
                                {tag}
                            </Button>
                        ))}
                    </div>
                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2 mt-2">
                        {filteredWorkers.map((w: any) => (
                            <Button key={w.id} variant={workerId === w.id ? 'success' : 'secondary'} onClick={() => setWorkerId(w.id)} className="h-auto py-3 text-[13px] leading-tight">
                                {w.full_name}
                            </Button>
                        ))}
                    </div>
                </div>

                {/* 2. БАТАРЕЯ */}
                <div className="flex flex-col gap-3 pt-2">
                    <span className="text-[#a1a1aa] font-black uppercase tracking-widest text-xs border-b border-[#27272a] pb-2">2. Батарея</span>
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
                        {BAT_TAGS.map(tag => (
                            <Button key={tag} size="sm" variant={activeBatTag === tag ? 'primary' : 'secondary'} onClick={() => setActiveBatTag(tag)}>
                                {tag}
                            </Button>
                        ))}
                    </div>
                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2 mt-2">
                        {filteredBatteries.map((b: any) => (
                            <Button key={b.id} variant={String(batteryId) === String(b.id) ? 'primary' : 'secondary'} onClick={() => setBatteryId(String(b.id))} className="h-auto py-3 text-[13px] leading-tight">
                                {b.name}
                            </Button>
                        ))}
                    </div>
                </div>

                {/* 3. КІЛЬКІСТЬ ТА ДІЯ */}
                <div className="flex flex-col gap-4 pt-2">
                    <span className="text-[#a1a1aa] font-black uppercase tracking-widest text-xs border-b border-[#27272a] pb-2">3. Процес та Кількість</span>
                    <div className="grid grid-cols-3 gap-2">
                        {TASK_TYPES.map(t => (
                            <Button key={t} variant={taskType === t ? 'primary' : 'secondary'} onClick={() => setTaskType(t)} size="lg">
                                {t}
                            </Button>
                        ))}
                    </div>

                    <div className="flex flex-col sm:flex-row gap-3 w-full mt-2">
                        <div className="flex-1 bg-[#09090b] rounded-[20px] border border-[#27272a] overflow-hidden flex items-center">
                            <input
                                type="tel"
                                inputMode="numeric"
                                value={amount}
                                onChange={(e) => setInputAmount(e.target.value)}
                                className="w-full h-[64px] bg-transparent text-center text-4xl font-black text-white outline-none placeholder:text-[#3f3f46]"
                                placeholder="0"
                            />
                        </div>
                        <Button
                            size="xl"
                            variant="success"
                            onClick={handleAdd}
                            disabled={addWorkLogMut.isPending || !workerId || !batteryId || !taskType || !amount}
                            isLoading={addWorkLogMut.isPending}
                            className="w-full sm:w-[200px] text-xl h-[64px] rounded-[20px]"
                        >
                            ДОДАТИ
                        </Button>
                    </div>
                </div>
            </div>

            {/* ІСТОРІЯ */}
            <div className="bg-[#18181b] rounded-3xl p-5 sm:p-8 shadow-xl border border-[#27272a]">
                <h3 className="text-lg text-white uppercase font-black tracking-widest border-b border-[#27272a] pb-4 mb-5 mt-0">Історія (Сьогодні)</h3>
                {aggregatedLogs.length === 0 ? (
                    <div className="text-center py-8 text-[#71717a] font-black uppercase tracking-widest text-sm bg-[#09090b] rounded-2xl border border-dashed border-[#27272a]">
                        Пусто
                    </div>
                ) : (
                    <div className="flex flex-col gap-3">
                        {aggregatedLogs.map((aggLog: any) => (
                            <div key={aggLog.key} onClick={() => setSelectedAggLog(aggLog)} className="flex justify-between items-center bg-[#09090b] p-4 sm:p-5 rounded-2xl border border-[#27272a] cursor-pointer hover:border-[#eab308] transition-colors shadow-sm">
                                <div className="flex flex-col min-w-0 pr-3 gap-1">
                                    <span className="text-base text-white font-black truncate">{aggLog.worker_name}</span>
                                    <span className="text-[#a1a1aa] text-xs font-bold truncate uppercase">
                                        <span className="text-[#eab308]">{aggLog.battery_name}</span> • {aggLog.task_type}
                                    </span>
                                </div>
                                <div className="bg-[#10b981]/15 text-[#10b981] px-4 py-2.5 rounded-xl text-lg font-black shrink-0">
                                    {aggLog.total_good}
                                </div>
                            </div>
                        ))}
                    </div>
                )}
            </div>
        </div>
    );
}