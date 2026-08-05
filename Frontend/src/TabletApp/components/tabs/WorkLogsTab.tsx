import { useState, useEffect, useMemo } from 'react';
import type { TaskType } from '@/types';
import { TASK_TYPES } from '@/types';
import { useAuthStore } from '@/store/useAuthStore';
import { useWorkersQuery, useCurrentShiftQuery, useActiveBatteriesQuery } from '@/features/foreman/api/foremanQueries';
import { useAddWorkLogMutation, useDeleteWorkLogMutation } from '@/features/foreman/api/foremanMutations';

import WorkLogHistoryModal from '@/TabletApp/components/modals/WorkLogHistoryModal';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/Input';

const PERIODS = [
    { id: 'MORNING', label: '🌅 Ранок' },
    { id: 'AFTERNOON', label: '☀️ День' },
    { id: 'EVENING', label: '🌙 Вечір' }
] as const;

const BAT_TAGS = ['Всі', 'EVE', 'Samsung', 'Molicel'];
const WORKER_TAGS = ['Всі', 'Пайщик', 'Сварщик', 'Збірка', 'Різноробочий'];

export default function WorkLogsTab() {
    const { workerCode: foremanCode } = useAuthStore();
    const { data: workersList = [] } = useWorkersQuery(foremanCode || '');
    const { data: shiftData } = useCurrentShiftQuery(foremanCode || '');
    const { data: dbBatteries = [] } = useActiveBatteriesQuery();

    const addWorkLogMut = useAddWorkLogMutation();
    const deleteWorkLogMut = useDeleteWorkLogMutation();

    const currentShiftId = shiftData?.status === 'success' ? shiftData.shift_id : null;
    const workLogs = shiftData?.status === 'success' ? shiftData.work_logs || [] : [];
    const safeWorkers = useMemo(() => Array.isArray(workersList) ? workersList : [], [workersList]);

    const [activePeriod, setActivePeriod] = useState<'MORNING' | 'AFTERNOON' | 'EVENING'>('MORNING');
    const [workerId, setWorkerId] = useState<number | ''>('');
    const [searchWorker, setSearchWorker] = useState<string>('');
    const [activeWorkerTag, setActiveWorkerTag] = useState<string>('Всі');

    const [batteryId, setBatteryId] = useState<string>('');
    const [searchBat, setSearchBat] = useState<string>('');
    const [activeBatTag, setActiveBatTag] = useState<string>('Всі');

    const [taskType, setTaskType] = useState<TaskType | ''>('');
    const [amount, setAmount] = useState<string>('');
    const [selectedAggLog, setSelectedAggLog] = useState<any>(null);

    // Авто-подбор задачи на основе специальности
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

    // Авто-подбор нормы при выборе батареи
    useEffect(() => {
        if (batteryId && dbBatteries.length > 0) {
            const bat = dbBatteries.find(b => String(b.id) === String(batteryId));
            if (bat) setAmount(String(bat.norm));
        }
    }, [batteryId, dbBatteries]);

    const filteredWorkers = useMemo(() => {
        let res = safeWorkers;
        if (activeWorkerTag !== 'Всі') {
            const map: Record<string, string> = { 'Пайщик': 'solderer', 'Сварщик': 'welder', 'Збірка': 'assembler', 'Різноробочий': 'handyman' };
            res = res.filter((w: any) => (w.specialization || '').includes(map[activeWorkerTag]));
        }
        if (searchWorker) res = res.filter((w: any) => w.full_name.toLowerCase().includes(searchWorker.toLowerCase()));
        return res;
    }, [safeWorkers, searchWorker, activeWorkerTag]);

    const filteredBatteries = useMemo(() => {
        let res = dbBatteries;
        if (activeBatTag !== 'Всі') {
            if (activeBatTag === 'Samsung') res = res.filter(b => b.name.includes('50S'));
            else if (activeBatTag === 'Molicel') res = res.filter(b => b.name.includes('P42A'));
            else res = res.filter(b => b.name.includes(activeBatTag));
        }
        if (searchBat) res = res.filter(b => b.name.toLowerCase().includes(searchBat.toLowerCase()));
        return res;
    }, [dbBatteries, searchBat, activeBatTag]);

    const aggregatedLogs = useMemo(() => {
        if (!workLogs) return [];
        const phaseLogs = workLogs.filter((log: any) => (log.time_period || 'MORNING') === activePeriod);
        const result: Record<string, any> = {};

        phaseLogs.forEach((log: any) => {
            const key = `${log.worker_id}_${log.battery_name}_${log.task_type}`;
            if (!result[key]) {
                const worker = safeWorkers.find((w: any) => w.id === log.worker_id) || { id: log.worker_id, full_name: 'Видалений працівник' };
                result[key] = { key, worker_id: log.worker_id, worker_name: worker.full_name, battery_name: log.battery_name, task_type: log.task_type, total_good: 0, total_defect: 0, history: [] };
            }
            if (log.is_defect) result[key].total_defect += log.amount;
            else result[key].total_good += log.amount;
            result[key].history.push(log);
        });

        return Object.values(result).sort((a: any, b: any) => a.worker_name.localeCompare(b.worker_name));
    }, [workLogs, safeWorkers, activePeriod]);

    const handleAdd = () => {
        if (!workerId || !batteryId || !taskType || !amount || !currentShiftId) return alert('Заповніть всі необхідні поля!');

        addWorkLogMut.mutate({
            shiftId: currentShiftId,
            workerId: Number(workerId),
            orderId: 0,
            taskType: taskType as TaskType,
            amount: Number(amount),
            timePeriod: activePeriod
        } as any);

        const currentIndex = filteredWorkers.findIndex((w: any) => w.id === Number(workerId));
        if (currentIndex >= 0 && currentIndex < filteredWorkers.length - 1) setWorkerId(filteredWorkers[currentIndex + 1].id);
        else setWorkerId('');

        setAmount('');
    };

    const handleAddDefect = (amountStr: string) => {
        if (!amountStr || Number(amountStr) <= 0 || !currentShiftId || !selectedAggLog) return;
        addWorkLogMut.mutate({
            shiftId: currentShiftId,
            workerId: selectedAggLog.worker_id,
            orderId: 0,
            taskType: selectedAggLog.task_type,
            amount: Number(amountStr),
            timePeriod: activePeriod,
            is_defect: true
        } as any);
        setSelectedAggLog(null);
    };

    const handleDelete = async (logId: number) => {
        if (window.confirm('Видалити цей запис?')) {
            deleteWorkLogMut.mutate(logId);
            setSelectedAggLog(null);
        }
    };

    return (
        <div className="flex flex-col gap-6 w-full animate-fade-in pb-12 overflow-x-hidden">
            <WorkLogHistoryModal
                aggLog={selectedAggLog}
                onClose={() => setSelectedAggLog(null)}
                onDelete={handleDelete}
                onAddDefect={handleAddDefect}
                isPending={addWorkLogMut.isPending || deleteWorkLogMut.isPending}
            />

            {/* Apple-style Segmented Control */}
            <div className="grid grid-cols-3 gap-2 bg-[#18181b] p-2 rounded-2xl border border-[#27272a]">
                {PERIODS.map(p => (
                    <Button
                        key={p.id}
                        variant={activePeriod === p.id ? 'primary' : 'ghost'}
                        onClick={() => setActivePeriod(p.id as any)}
                        size="md"
                    >
                        {p.label}
                    </Button>
                ))}
            </div>

            {/* ГОЛОВНА КАРТКА ДОДАВАННЯ ВИРОБІТКУ */}
            <div className="bg-[#18181b] p-6 rounded-3xl shadow-xl flex flex-col gap-6 border border-[#27272a]">

                <h2 className="text-xl font-black text-white uppercase tracking-widest border-b border-[#27272a] pb-4 m-0">
                    ➕ Додати виробіток
                </h2>

                {/* БЛОК 1: ПРАЦІВНИК */}
                <div className="flex flex-col gap-4">
                    <span className="text-[#a1a1aa] font-black uppercase tracking-widest text-xs">1. Працівник</span>
                    <Input
                        placeholder="🔍 Пошук (напр. Іван)..."
                        value={searchWorker}
                        onChange={(e) => setSearchWorker(e.target.value)}
                        inputSize="lg"
                    />

                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-2">
                        {WORKER_TAGS.map(tag => (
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

                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3 max-h-[220px] overflow-y-auto pr-2 custom-scrollbar">
                        {filteredWorkers.length === 0 && <span className="text-[#71717a] text-sm font-bold col-span-full">Не знайдено</span>}
                        {filteredWorkers.map((w: any) => (
                            <Button
                                key={w.id}
                                variant={workerId === w.id ? 'success' : 'secondary'}
                                onClick={() => setWorkerId(w.id)}
                                className="h-auto py-3 text-[13px] leading-tight break-words"
                            >
                                {w.full_name}
                            </Button>
                        ))}
                    </div>
                </div>

                {/* БЛОК 2: БАТАРЕЯ */}
                <div className="flex flex-col gap-4 pt-6 border-t border-[#27272a]">
                    <span className="text-[#a1a1aa] font-black uppercase tracking-widest text-xs">2. Модель батареї</span>
                    <Input
                        placeholder="🔋 Пошук батареї..."
                        value={searchBat}
                        onChange={(e) => setSearchBat(e.target.value)}
                        inputSize="lg"
                    />

                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                        {BAT_TAGS.map(tag => (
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

                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3 max-h-[220px] overflow-y-auto pr-2 custom-scrollbar">
                        {filteredBatteries.length === 0 && <span className="text-[#71717a] text-sm font-bold col-span-full">Не знайдено</span>}
                        {filteredBatteries.map((b: any) => (
                            <Button
                                key={b.id}
                                variant={String(batteryId) === String(b.id) ? 'primary' : 'secondary'}
                                onClick={() => setBatteryId(String(b.id))}
                                className="h-auto py-3 text-[13px] leading-tight break-words"
                            >
                                {b.name}
                            </Button>
                        ))}
                    </div>
                </div>

                {/* БЛОК 3: ОПЕРАЦІЯ ТА КІЛЬКІСТЬ */}
                <div className="flex flex-col gap-4 pt-6 border-t border-[#27272a]">
                    <span className="text-[#a1a1aa] font-black uppercase tracking-widest text-xs">3. Фіксація результату</span>

                    <div className="grid grid-cols-3 gap-3">
                        {TASK_TYPES.map(t => (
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

                    <div className="flex flex-col sm:flex-row gap-4 w-full mt-2 items-end">
                        <div className="w-full flex-1">
                            <Input
                                type="number"
                                label="Кількість (шт.)"
                                inputSize="xl"
                                value={amount}
                                onChange={(e) => setAmount(e.target.value)}
                                className="text-center text-3xl font-black"
                                placeholder="0"
                            />
                        </div>
                        <Button
                            size="xl"
                            variant="success"
                            onClick={handleAdd}
                            disabled={addWorkLogMut.isPending || !workerId || !batteryId || !taskType || !amount}
                            isLoading={addWorkLogMut.isPending}
                            className="w-full sm:w-[220px] text-lg"
                        >
                            ДОДАТИ
                        </Button>
                    </div>
                </div>
            </div>

            {/* СПИСОК ЗБЕРЕЖЕНИХ ЗАПИСІВ */}
            <div className="bg-[#18181b] rounded-3xl p-6 shadow-xl border border-[#27272a]">
                <h3 className="text-lg text-white uppercase font-black tracking-widest border-b border-[#27272a] pb-4 mb-5 mt-0">
                    📋 Записи
                </h3>

                {aggregatedLogs.length === 0 ? (
                    <div className="text-center py-10 text-[#71717a] font-black uppercase tracking-widest text-sm bg-[#09090b] rounded-2xl border border-dashed border-[#27272a]">
                        Немає записів за цей період
                    </div>
                ) : (
                    <div className="flex flex-col gap-3">
                        {aggregatedLogs.map((aggLog: any) => (
                            <div
                                key={aggLog.key}
                                onClick={() => setSelectedAggLog(aggLog)}
                                className="flex justify-between items-center bg-[#09090b] p-4 sm:p-5 rounded-2xl border border-[#27272a] cursor-pointer hover:border-[#eab308] transition-all shadow-sm group"
                            >
                                <div className="flex flex-col min-w-0 pr-3 gap-1">
                                    <span className="text-base text-white font-black truncate group-hover:text-[#eab308] transition-colors">{aggLog.worker_name}</span>
                                    <span className="text-[#a1a1aa] text-sm font-bold truncate uppercase">
                                        <span className="text-[#eab308]">{aggLog.battery_name}</span> • {aggLog.task_type}
                                    </span>
                                </div>
                                <div className="text-right shrink-0">
                                    <div className="bg-[#10b981]/15 text-[#10b981] px-4 py-2 rounded-xl text-base font-black">
                                        {aggLog.total_good} шт.
                                    </div>
                                    {aggLog.total_defect > 0 && (
                                        <div className="text-[#ef4444] text-xs font-black uppercase tracking-widest mt-2 text-right">
                                            {aggLog.total_defect} брак
                                        </div>
                                    )}
                                </div>
                            </div>
                        ))}
                    </div>
                )}
            </div>
        </div>
    );
}