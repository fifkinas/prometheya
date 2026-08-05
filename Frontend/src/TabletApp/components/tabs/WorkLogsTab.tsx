import { useState, useEffect, useMemo } from 'react';
import type { TaskType } from '@/types';
import { TASK_TYPES } from '@/types';
import { useAuthStore } from '@/store/useAuthStore';
import { useWorkersQuery, useCurrentShiftQuery, useActiveBatteriesQuery } from '@/features/foreman/api/foremanQueries';
import { useAddWorkLogMutation, useDeleteWorkLogMutation } from '@/features/foreman/api/foremanMutations';

import WorkLogHistoryModal from '@/TabletApp/components/modals/WorkLogHistoryModal';

const PERIODS = [
    { id: 'MORNING', label: '🌅 Ранок', bgActive: 'bg-[#0a84ff]', textActive: 'text-[#0a84ff]' },
    { id: 'AFTERNOON', label: '☀️ День', bgActive: 'bg-[#ff9f0a]', textActive: 'text-[#ff9f0a]' },
    { id: 'EVENING', label: '🌙 Вечір', bgActive: 'bg-[#bf5af2]', textActive: 'text-[#bf5af2]' }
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

    const activePeriodData = PERIODS.find(p => p.id === activePeriod) || PERIODS[0];

    // Утиліта для приховування скролбарів (щоб не дублювати класи)
    const scrollClasses = "flex gap-2.5 overflow-x-auto [&::-webkit-scrollbar]:hidden [-ms-overflow-style:none] [scrollbar-width:none] pb-2 pt-1 scroll-smooth";

    return (
        <div className="flex flex-col gap-6 w-full animate-fade-in pb-12 overflow-x-hidden">

            <WorkLogHistoryModal
                aggLog={selectedAggLog}
                onClose={() => setSelectedAggLog(null)}
                onDelete={handleDelete}
                onAddDefect={handleAddDefect}
                isPending={addWorkLogMut.isPending || deleteWorkLogMut.isPending}
            />

            {/* Apple-style Segmented Control для вибору періоду */}
            <div className="flex bg-[#1c1c1e] p-1.5 rounded-[18px] border border-white/5 shadow-sm">
                {PERIODS.map(p => {
                    const isActive = activePeriod === p.id;
                    return (
                        <button
                            key={p.id}
                            onClick={() => setActivePeriod(p.id as any)}
                            className={`flex-1 py-3 sm:py-3.5 rounded-[14px] text-[13px] sm:text-[15px] font-semibold transition-all duration-300 border-none cursor-pointer tracking-wide ${isActive ? `${p.bgActive} text-white shadow-md` : 'bg-transparent text-[#8e8e93] hover:text-[#a1a1aa]'}`}
                        >
                            {p.label}
                        </button>
                    );
                })}
            </div>

            {/* ГОЛОВНА КАРТКА ДОДАВАННЯ ВИРОБІТКУ */}
            <div className="bg-[#1c1c1e] p-5 sm:p-8 rounded-[32px] shadow-2xl flex flex-col gap-6 sm:gap-8 border border-white/5 relative overflow-hidden">

                {/* М'яке світіння зверху картки */}
                <div className={`absolute top-0 left-0 right-0 h-1 ${activePeriodData.bgActive} opacity-70`}></div>

                <div className="flex items-center gap-3 border-b border-white/5 pb-4 mt-2">
                    <div className={`w-10 h-10 rounded-full flex items-center justify-center text-white text-xl shadow-lg ${activePeriodData.bgActive}`}>
                        <span className="opacity-90">➕</span>
                    </div>
                    <h2 className="m-0 text-[18px] sm:text-[22px] font-semibold text-white tracking-wide">Додати виробіток</h2>
                </div>

                {/* БЛОК 1: ПРАЦІВНИК */}
                <div className="flex flex-col gap-3">
                    <span className="text-[#8e8e93] font-semibold uppercase tracking-widest text-[12px] pl-1">1. Працівник</span>

                    <div className="relative">
                        <div className="absolute inset-y-0 left-4 flex items-center pointer-events-none">
                            <span className="text-[#8e8e93] text-[16px]">🔍</span>
                        </div>
                        <input
                            type="text"
                            placeholder="Пошук (напр. Іван)..."
                            className="w-full bg-black/30 text-white border border-white/5 focus:border-[#0a84ff]/50 focus:ring-2 focus:ring-[#0a84ff]/20 rounded-[16px] pl-11 pr-4 py-3.5 text-[16px] font-medium outline-none transition-all shadow-inner"
                            value={searchWorker}
                            onChange={(e) => setSearchWorker(e.target.value)}
                        />
                    </div>

                    {/* Фільтри посад (Чіпи) */}
                    <div className={scrollClasses}>
                        {WORKER_TAGS.map(tag => {
                            const isActive = activeWorkerTag === tag;
                            return (
                                <button
                                    key={tag}
                                    onClick={() => setActiveWorkerTag(tag)}
                                    className={`shrink-0 px-4 py-2 rounded-full text-[13px] font-medium cursor-pointer transition-all ${isActive ? 'bg-[#0a84ff] text-white shadow-md border-none' : 'bg-[#2c2c2e] text-[#8e8e93] border-none hover:bg-[#3a3a3c]'}`}
                                >
                                    {tag}
                                </button>
                            )
                        })}
                    </div>

                    {/* Результати пошуку (Горизонтальний скрол) */}
                    <div className={scrollClasses}>
                        {filteredWorkers.length === 0 && <span className="text-[#71717a] text-[13px] font-medium italic ml-2">Не знайдено</span>}
                        {filteredWorkers.map((w: any) => {
                            const isActive = workerId === w.id;
                            return (
                                <button
                                    key={w.id}
                                    onClick={() => setWorkerId(w.id)}
                                    className={`shrink-0 px-5 py-3.5 rounded-[16px] font-semibold text-[14px] sm:text-[15px] cursor-pointer transition-all duration-200 border ${isActive ? 'bg-[#34c759] border-[#34c759] text-black shadow-lg shadow-[#34c759]/20' : 'bg-black/30 border-white/5 text-[#a1a1aa] hover:bg-[#2c2c2e]'}`}
                                >
                                    {w.full_name}
                                </button>
                            )
                        })}
                    </div>
                </div>

                {/* БЛОК 2: БАТАРЕЯ */}
                <div className="flex flex-col gap-3 pt-4 border-t border-white/5">
                    <span className="text-[#8e8e93] font-semibold uppercase tracking-widest text-[12px] pl-1">2. Модель батареї</span>

                    <div className="relative">
                        <div className="absolute inset-y-0 left-4 flex items-center pointer-events-none">
                            <span className="text-[#8e8e93] text-[16px]">🔋</span>
                        </div>
                        <input
                            type="text"
                            placeholder="Пошук батареї..."
                            className="w-full bg-black/30 text-white border border-white/5 focus:border-[#eab308]/50 focus:ring-2 focus:ring-[#eab308]/20 rounded-[16px] pl-11 pr-4 py-3.5 text-[16px] font-medium outline-none transition-all shadow-inner"
                            value={searchBat}
                            onChange={(e) => setSearchBat(e.target.value)}
                        />
                    </div>

                    {/* Фільтри батарей */}
                    <div className={scrollClasses}>
                        {BAT_TAGS.map(tag => {
                            const isActive = activeBatTag === tag;
                            return (
                                <button
                                    key={tag}
                                    onClick={() => setActiveBatTag(tag)}
                                    className={`shrink-0 px-4 py-2 rounded-full text-[13px] font-medium cursor-pointer transition-all ${isActive ? 'bg-[#eab308] text-black shadow-md border-none' : 'bg-[#2c2c2e] text-[#8e8e93] border-none hover:bg-[#3a3a3c]'}`}
                                >
                                    {tag}
                                </button>
                            )
                        })}
                    </div>

                    {/* Результати батарей */}
                    <div className={scrollClasses}>
                        {filteredBatteries.length === 0 && <span className="text-[#71717a] text-[13px] font-medium italic ml-2">Не знайдено</span>}
                        {filteredBatteries.map((b: any) => {
                            const isActive = String(batteryId) === String(b.id);
                            return (
                                <button
                                    key={b.id}
                                    onClick={() => setBatteryId(String(b.id))}
                                    className={`shrink-0 px-5 py-3.5 rounded-[16px] font-semibold text-[14px] sm:text-[15px] cursor-pointer transition-all duration-200 border ${isActive ? 'bg-[#eab308] border-[#eab308] text-black shadow-lg shadow-[#eab308]/20' : 'bg-black/30 border-white/5 text-[#a1a1aa] hover:bg-[#2c2c2e]'}`}
                                >
                                    {b.name}
                                </button>
                            )
                        })}
                    </div>
                </div>

                {/* БЛОК 3: ОПЕРАЦІЯ ТА КІЛЬКІСТЬ */}
                <div className="flex flex-col gap-4 pt-5 border-t border-white/5">
                    <span className="text-[#8e8e93] font-semibold uppercase tracking-widest text-[12px] pl-1">3. Фіксація результату</span>

                    {/* Вибір операції */}
                    <div className="flex bg-black/30 p-1.5 rounded-[20px] border border-white/5 w-full">
                        {TASK_TYPES.map(t => {
                            const isActive = taskType === t;
                            return (
                                <button
                                    key={t}
                                    onClick={() => setTaskType(t)}
                                    className={`flex-1 py-3.5 rounded-[16px] border-none font-semibold text-[14px] sm:text-[15px] cursor-pointer transition-all ${isActive ? 'bg-[#0a84ff] text-white shadow-md' : 'bg-transparent text-[#71717a] hover:text-[#a1a1aa]'}`}
                                >
                                    {t}
                                </button>
                            )
                        })}
                    </div>

                    {/* Інпут та кнопка (Мобільний адаптив: Стовпчик на телефоні, рядок на ПК) */}
                    <div className="flex flex-col sm:flex-row gap-4 w-full">

                        {/* Інпут кількості */}
                        <div className="flex items-center bg-black/40 rounded-[16px] border border-white/10 focus-within:border-[#34c759] focus-within:ring-2 focus-within:ring-[#34c759]/20 transition-all flex-1 px-5 h-[60px] shadow-inner">
                            <span className="text-[#8e8e93] font-medium text-[14px] mr-3">К-сть:</span>
                            <input
                                type="number"
                                className="w-full bg-transparent border-none text-white text-[24px] font-semibold p-1 outline-none text-center"
                                value={amount}
                                onChange={(e) => setAmount(e.target.value)}
                            />
                            <span className="text-[#8e8e93] font-medium text-[14px] ml-3">шт.</span>
                        </div>

                        {/* Кнопка "Додати" */}
                        <button
                            onClick={handleAdd}
                            disabled={addWorkLogMut.isPending}
                            className="w-full sm:w-[180px] h-[60px] bg-[#34c759] hover:bg-[#28a745] active:bg-[#208c37] text-black border-none rounded-[16px] text-[16px] font-bold uppercase tracking-wider cursor-pointer transition-all disabled:opacity-50 shadow-[0_4px_14px_rgba(52,199,89,0.3)]"
                        >
                            {addWorkLogMut.isPending ? '⏳...' : 'ДОДАТИ'}
                        </button>
                    </div>
                </div>
            </div>

            {/* СПИСОК ЗБЕРЕЖЕНИХ ЗАПИСІВ */}
            <div className="bg-[#1c1c1e] rounded-[32px] p-5 sm:p-8 shadow-xl border border-white/5">
                <div className="flex items-center gap-3 mb-5 border-b border-white/5 pb-4">
                    <div className={`w-8 h-8 rounded-full flex items-center justify-center text-white text-sm shadow-md ${activePeriodData.bgActive}`}>
                        <span className="opacity-90">📋</span>
                    </div>
                    <h3 className="m-0 text-[14px] sm:text-[15px] text-white uppercase font-bold tracking-widest">
                        Записи ({activePeriodData.label.split(' ')[1]})
                    </h3>
                </div>

                {aggregatedLogs.length === 0 ? (
                    <div className="text-center py-10 text-[#71717a] font-medium text-[14px] bg-black/20 rounded-[20px] border border-dashed border-white/5">
                        Немає записів за цей період
                    </div>
                ) : (
                    <div className="flex flex-col gap-3">
                        {aggregatedLogs.map((aggLog: any) => (
                            <div
                                key={aggLog.key}
                                onClick={() => setSelectedAggLog(aggLog)}
                                className="flex justify-between items-center bg-black/30 p-4 sm:p-5 rounded-[20px] border border-white/5 cursor-pointer hover:border-white/20 hover:bg-[#2c2c2e]/50 transition-all shadow-sm group"
                            >
                                <div className="flex flex-col min-w-0 pr-3 gap-1">
                                    <span className="text-[16px] text-white font-semibold truncate group-hover:text-[#0a84ff] transition-colors">{aggLog.worker_name}</span>
                                    <span className="text-[#8e8e93] text-[13px] font-medium truncate">
                                        <span className="text-[#eab308]">{aggLog.battery_name}</span> • {aggLog.task_type}
                                    </span>
                                </div>
                                <div className="text-right shrink-0">
                                    <div className="bg-[#34c759]/15 text-[#34c759] px-3.5 py-1.5 rounded-[12px] text-[15px] font-semibold">
                                        {aggLog.total_good} шт.
                                    </div>
                                    {aggLog.total_defect > 0 && (
                                        <div className="text-[#ff3b30] text-[11px] font-bold uppercase tracking-widest mt-1.5 text-right">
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