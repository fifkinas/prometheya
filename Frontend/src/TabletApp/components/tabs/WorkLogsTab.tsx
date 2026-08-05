import { useState, useEffect, useMemo } from 'react';
import type { TaskType } from '@/types';
import { TASK_TYPES } from '@/types';
import { useAuthStore } from '@/store/useAuthStore';
import { useWorkersQuery, useCurrentShiftQuery, useActiveBatteriesQuery } from '@/features/foreman/api/foremanQueries';
import { useAddWorkLogMutation, useDeleteWorkLogMutation } from '@/features/foreman/api/foremanMutations';

import WorkLogHistoryModal from '@/TabletApp/components/modals/WorkLogHistoryModal';

const PERIODS = [
    { id: 'MORNING', label: '🌅 Ранок (до обіду)' },
    { id: 'AFTERNOON', label: '☀️ День (після обіду)' },
    { id: 'EVENING', label: '🌙 Вечір (додатково)' }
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
        if (!workerId || !batteryId || !taskType || !amount || !currentShiftId) return alert('Заповніть всі поля!');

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
        <div className="flex flex-col gap-6 w-full animate-fade-in pb-12">
            <WorkLogHistoryModal
                aggLog={selectedAggLog}
                onClose={() => setSelectedAggLog(null)}
                onDelete={handleDelete}
                onAddDefect={handleAddDefect}
                isPending={addWorkLogMut.isPending || deleteWorkLogMut.isPending}
            />

            {/* Apple-style Segmented Control */}
            <div className="flex bg-[#1c1c1e] p-1.5 rounded-[24px] shadow-sm border border-white/5">
                {PERIODS.map(p => {
                    const isActive = activePeriod === p.id;
                    return (
                        <button
                            key={p.id}
                            onClick={() => setActivePeriod(p.id as any)}
                            className={`flex-1 py-3.5 rounded-[20px] text-[15px] font-bold transition-all duration-300 tracking-wide ${isActive ? 'bg-[#2c2c2e] text-white shadow-md' : 'bg-transparent text-[#8e8e93] hover:text-[#a1a1aa]'}`}
                        >
                            {p.label}
                        </button>
                    );
                })}
            </div>

            {/* ГОЛОВНА КАРТКА ДОДАВАННЯ */}
            <div className="bg-[#1c1c1e] p-6 sm:p-8 rounded-[32px] border border-white/5 shadow-2xl flex flex-col gap-8">

                <div className="flex items-center gap-4 border-b border-white/10 pb-4">
                    <div className="w-12 h-12 rounded-full bg-[#0a84ff]/20 flex items-center justify-center text-[#0a84ff] text-2xl">➕</div>
                    <h2 className="m-0 text-2xl uppercase font-black text-white tracking-widest">Новий запис</h2>
                </div>

                {/* БЛОК 1: ПРАЦІВНИК */}
                <div className="flex flex-col gap-4">
                    <span className="text-[#a1a1aa] font-black uppercase tracking-widest text-[13px]">1. Працівник</span>

                    <input
                        type="text"
                        placeholder="🔍 Пошук (напр. Іван)..."
                        className="w-full bg-black/40 text-white border border-white/10 focus:border-[#0a84ff] rounded-[20px] px-6 py-4 text-[16px] font-semibold outline-none transition-colors"
                        value={searchWorker}
                        onChange={(e) => setSearchWorker(e.target.value)}
                    />

                    <div className="flex gap-2 overflow-x-auto scrollbar-hide pb-2">
                        {WORKER_TAGS.map(tag => {
                            const isActive = activeWorkerTag === tag;
                            return (
                                <button
                                    key={tag}
                                    onClick={() => setActiveWorkerTag(tag)}
                                    className={`shrink-0 px-5 py-2.5 rounded-[16px] text-[14px] font-bold border cursor-pointer transition-all ${isActive ? 'bg-[#0a84ff] text-white border-[#0a84ff] shadow-lg shadow-[#0a84ff]/20' : 'bg-transparent text-[#8e8e93] border-white/10 hover:border-white/30'}`}
                                >
                                    {tag}
                                </button>
                            )
                        })}
                    </div>

                    <div className="flex gap-3 overflow-x-auto scrollbar-hide pb-2">
                        {filteredWorkers.length === 0 && <span className="text-[#71717a] text-sm font-bold italic ml-2">Не знайдено</span>}
                        {filteredWorkers.map((w: any) => {
                            const isActive = workerId === w.id;
                            return (
                                <button
                                    key={w.id}
                                    onClick={() => setWorkerId(w.id)}
                                    className={`shrink-0 px-6 py-4 rounded-[20px] font-black tracking-wide border cursor-pointer transition-all duration-200 ${isActive ? 'bg-[#34c759] border-[#34c759] text-black shadow-lg shadow-[#34c759]/20 scale-[1.02]' : 'bg-[#2c2c2e]/50 border-white/5 text-[#a1a1aa] hover:bg-[#3a3a3c]'}`}
                                >
                                    {w.full_name}
                                </button>
                            )
                        })}
                    </div>
                </div>

                {/* БЛОК 2: БАТАРЕЯ */}
                <div className="flex flex-col gap-4 pt-6 border-t border-white/5">
                    <span className="text-[#a1a1aa] font-black uppercase tracking-widest text-[13px]">2. Модель батареї</span>

                    <input
                        type="text"
                        placeholder="🔍 Пошук батареї..."
                        className="w-full bg-black/40 text-white border border-white/10 focus:border-[#eab308] rounded-[20px] px-6 py-4 text-[16px] font-semibold outline-none transition-colors"
                        value={searchBat}
                        onChange={(e) => setSearchBat(e.target.value)}
                    />

                    <div className="flex gap-2 overflow-x-auto scrollbar-hide pb-2">
                        {BAT_TAGS.map(tag => {
                            const isActive = activeBatTag === tag;
                            return (
                                <button
                                    key={tag}
                                    onClick={() => setActiveBatTag(tag)}
                                    className={`shrink-0 px-5 py-2.5 rounded-[16px] text-[14px] font-bold border cursor-pointer transition-all ${isActive ? 'bg-[#eab308] text-black border-[#eab308] shadow-lg shadow-[#eab308]/20' : 'bg-transparent text-[#8e8e93] border-white/10 hover:border-white/30'}`}
                                >
                                    {tag}
                                </button>
                            )
                        })}
                    </div>

                    <div className="flex gap-3 overflow-x-auto scrollbar-hide pb-2">
                        {filteredBatteries.length === 0 && <span className="text-[#71717a] text-sm font-bold italic ml-2">Не знайдено</span>}
                        {filteredBatteries.map((b: any) => {
                            const isActive = String(batteryId) === String(b.id);
                            return (
                                <button
                                    key={b.id}
                                    onClick={() => setBatteryId(String(b.id))}
                                    className={`shrink-0 px-6 py-4 rounded-[20px] font-black tracking-wide border cursor-pointer transition-all duration-200 ${isActive ? 'bg-[#34c759] border-[#34c759] text-black shadow-lg shadow-[#34c759]/20 scale-[1.02]' : 'bg-[#2c2c2e]/50 border-white/5 text-[#a1a1aa] hover:bg-[#3a3a3c]'}`}
                                >
                                    {b.name}
                                </button>
                            )
                        })}
                    </div>
                </div>

                {/* БЛОК 3: ОПЕРАЦІЯ ТА КІЛЬКІСТЬ */}
                <div className="flex flex-col lg:flex-row gap-5 pt-6 border-t border-white/5">

                    <div className="flex bg-black/40 p-1.5 rounded-[24px] border border-white/10 flex-1">
                        {TASK_TYPES.map(t => {
                            const isActive = taskType === t;
                            return (
                                <button
                                    key={t}
                                    onClick={() => setTaskType(t)}
                                    className={`flex-1 py-4 rounded-[20px] border-none font-black text-[15px] cursor-pointer transition-all ${isActive ? 'bg-[#0a84ff] text-white shadow-md' : 'bg-transparent text-[#8e8e93] hover:text-[#a1a1aa]'}`}
                                >
                                    {t}
                                </button>
                            )
                        })}
                    </div>

                    <div className="flex gap-3 flex-1 h-[60px]">
                        <div className="flex items-center bg-black/40 rounded-[24px] border border-white/10 focus-within:border-[#34c759] transition-colors flex-1 px-5">
                            <span className="text-[#8e8e93] font-bold text-[14px] uppercase tracking-widest">К-сть:</span>
                            <input
                                type="number"
                                className="w-full bg-transparent border-none text-white text-3xl font-black p-2 outline-none text-center"
                                value={amount}
                                onChange={(e) => setAmount(e.target.value)}
                            />
                            <span className="text-[#8e8e93] font-bold text-[14px] uppercase">шт.</span>
                        </div>

                        <button
                            onClick={handleAdd}
                            disabled={addWorkLogMut.isPending}
                            className="bg-[#34c759] text-black border-none rounded-[24px] px-8 text-[18px] font-black uppercase tracking-widest cursor-pointer hover:bg-[#28a745] transition-transform active:scale-95 disabled:opacity-50 shadow-[0_10px_20px_rgba(52,199,89,0.2)]"
                        >
                            {addWorkLogMut.isPending ? '⏳...' : 'Додати'}
                        </button>
                    </div>
                </div>
            </div>

            {/* СПИСОК ЗБЕРЕЖЕНИХ ЗАПИСІВ */}
            <div className="bg-[#1c1c1e] rounded-[32px] p-6 sm:p-8 border border-white/5 shadow-lg">
                <div className="flex items-center gap-3 mb-6 border-b border-white/10 pb-4">
                    <div className="w-10 h-10 rounded-full bg-[#bf5af2]/20 flex items-center justify-center text-[#bf5af2] text-xl">📋</div>
                    <h3 className="m-0 text-[16px] text-white uppercase font-black tracking-widest">
                        ЗАПИСИ ЗА ПЕРІОД
                    </h3>
                </div>

                {aggregatedLogs.length === 0 ? (
                    <div className="text-center py-12 text-[#71717a] font-bold uppercase tracking-widest text-sm bg-black/20 rounded-[24px] border border-dashed border-white/10">Немає записів за цей період</div>
                ) : (
                    <div className="flex flex-col gap-3">
                        {aggregatedLogs.map((aggLog: any) => (
                            <div
                                key={aggLog.key}
                                onClick={() => setSelectedAggLog(aggLog)}
                                className="flex justify-between items-center bg-[#2c2c2e]/40 p-5 sm:px-6 rounded-[24px] border border-white/5 cursor-pointer hover:border-[#0a84ff]/50 hover:bg-[#2c2c2e] transition-all hover:-translate-y-0.5 shadow-sm group"
                            >
                                <div className="flex flex-col gap-1.5 min-w-0 pr-4">
                                    <span className="text-[18px] text-white font-black truncate group-hover:text-[#0a84ff] transition-colors">{aggLog.worker_name}</span>
                                    <span className="text-[#8e8e93] text-[13px] font-bold tracking-wide truncate">
                                        <span className="text-[#eab308]">{aggLog.battery_name}</span> • {aggLog.task_type}
                                    </span>
                                </div>
                                <div className="text-right flex flex-col items-end shrink-0">
                                    <div className="bg-[#34c759]/15 border border-[#34c759]/30 text-[#34c759] px-4 py-2 rounded-xl text-[17px] font-black tracking-wider">
                                        {aggLog.total_good} шт.
                                    </div>
                                    {aggLog.total_defect > 0 && (
                                        <div className="text-[#ff3b30] text-[12px] font-black uppercase tracking-widest mt-2">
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