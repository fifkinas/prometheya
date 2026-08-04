import { useState, useEffect, useMemo } from 'react';
import { createPortal } from 'react-dom';
import type { TaskType } from '@/types';
import { TASK_TYPES } from '@/types';
import { useAuthStore } from '@/store/useAuthStore';
import { useWorkersQuery, useCurrentShiftQuery } from '@/features/foreman/api/foremanQueries';
import { useAddWorkLogMutation, useDeleteWorkLogMutation } from '@/features/foreman/api/foremanMutations';

const PERIODS = [
    { id: 'MORNING', label: '🌅 Ранок (до обіду)', color: '#3b82f6' },
    { id: 'AFTERNOON', label: '☀️ День (після обіду)', color: '#eab308' },
    { id: 'EVENING', label: '🌙 Вечір (додатково)', color: '#8b5cf6' }
] as const;

const BAT_TAGS = ['Всі', 'EVE', 'Samsung', 'Molicel'];
const WORKER_TAGS = ['Всі', 'Пайщик', 'Сварщик', 'Збірка', 'Різноробочий'];

export default function WorkLogsTab() {
    // 1. Самостійно дістаємо токен та дані з кешу
    const { workerCode: foremanCode } = useAuthStore();
    const { data: workersList = [] } = useWorkersQuery(foremanCode || '');
    const { data: shiftData } = useCurrentShiftQuery(foremanCode || '');

    // 2. Підключаємо мутації
    const addWorkLogMut = useAddWorkLogMutation();
    const deleteWorkLogMut = useDeleteWorkLogMutation();

    const currentShiftId = shiftData?.status === 'success' ? shiftData.shift_id : null;
    const workLogs = shiftData?.status === 'success' ? shiftData.work_logs || [] : [];
    const safeWorkers = useMemo(() => Array.isArray(workersList) ? workersList : [], [workersList]);

    const [activePeriod, setActivePeriod] = useState<'MORNING' | 'AFTERNOON' | 'EVENING'>('MORNING');
    const [dbBatteries, setDbBatteries] = useState<any[]>([]);

    const [workerId, setWorkerId] = useState<number | ''>('');
    const [searchWorker, setSearchWorker] = useState<string>('');
    const [activeWorkerTag, setActiveWorkerTag] = useState<string>('Всі');

    const [batteryId, setBatteryId] = useState<string>('');
    const [searchBat, setSearchBat] = useState<string>('');
    const [activeBatTag, setActiveBatTag] = useState<string>('Всі');

    const [taskType, setTaskType] = useState<TaskType | ''>('');
    const [amount, setAmount] = useState<string>('');

    const [selectedAggLog, setSelectedAggLog] = useState<any>(null);
    const [defectAmount, setDefectAmount] = useState('');

    useEffect(() => {
        fetch('/api/v1/foreman/batteries/active', { credentials: 'include' })
            .then(res => res.json()).then(data => setDbBatteries(Array.isArray(data) ? data : []))
            .catch(() => setDbBatteries([]));
    }, []);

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

    const handleAddDefect = () => {
        if (!defectAmount || Number(defectAmount) <= 0 || !currentShiftId) return;
        addWorkLogMut.mutate({
            shiftId: currentShiftId,
            workerId: selectedAggLog.worker_id,
            orderId: 0,
            taskType: selectedAggLog.task_type,
            amount: Number(defectAmount),
            timePeriod: activePeriod,
            is_defect: true // Передаємо що це брак
        } as any);
        setDefectAmount(''); setSelectedAggLog(null);
    };

    const handleDelete = async (logId: number) => {
        if (window.confirm('Видалити цей запис?')) {
            deleteWorkLogMut.mutate(logId);
            setSelectedAggLog(null);
        }
    };

    const activeColor = PERIODS.find(p => p.id === activePeriod)?.color || '#eab308';
    const btnStyle = (isActive: boolean) => `px-3 py-1.5 rounded-lg text-sm font-bold border-none cursor-pointer transition-colors ${isActive ? 'bg-[#eab308] text-black' : 'bg-[#27272a] text-[#a1a1aa]'}`;

    return (
        <div className="flex flex-col gap-5 w-full animate-fade-in">
            {/* МОДАЛКА БРАКУ ТА ІСТОРІЇ */}
            {selectedAggLog && createPortal(
                <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-5" onClick={() => setSelectedAggLog(null)}>
                    <div className="bg-[#121214] border border-[#3f3f46] p-6 rounded-2xl w-full max-w-[420px]" onClick={e => e.stopPropagation()}>
                        <h2 className="text-white text-xl mt-0 uppercase font-black">{selectedAggLog.worker_name}</h2>
                        <div className="text-[#eab308] font-bold mb-4">{selectedAggLog.battery_name} ({selectedAggLog.task_type})</div>

                        <div className="bg-[#09090b] rounded-xl p-3 mb-5 border border-[#27272a] max-h-[200px] overflow-y-auto">
                            <div className="text-xs text-[#a1a1aa] uppercase mb-2 font-bold">Історія записів:</div>
                            {selectedAggLog.history.map((log: any) => (
                                <div key={log.id} className="flex justify-between items-center py-2 border-b border-[#18181b] last:border-0">
                                    <div className="flex gap-2 items-center">
                                        <span className={`font-black text-lg ${log.is_defect ? 'text-red-500' : 'text-[#10b981]'}`}>{log.is_defect ? '-' : '+'}{log.amount} шт.</span>
                                        {log.is_defect && <span className="bg-red-500/20 text-red-500 px-2 py-0.5 rounded text-[0.7rem] font-bold">БРАК</span>}
                                    </div>
                                    <button disabled={deleteWorkLogMut.isPending} onClick={() => handleDelete(log.id)} className="bg-transparent border border-[#3f3f46] text-[#71717a] rounded-lg px-2 py-1 cursor-pointer hover:bg-[#27272a] transition-colors disabled:opacity-50">Видалити</button>
                                </div>
                            ))}
                        </div>

                        <div className="bg-red-500/10 border border-red-500/30 rounded-xl p-4">
                            <div className="text-red-500 font-bold mb-3 text-sm uppercase">Зафіксувати брак</div>
                            <div className="flex gap-3">
                                <input type="number" placeholder="Кількість..." value={defectAmount} onChange={e => setDefectAmount(e.target.value)} className="w-full bg-[#000] text-white border border-red-500 rounded-lg px-3 py-2 text-lg text-center outline-none"/>
                                <button onClick={handleAddDefect} disabled={addWorkLogMut.isPending} className="bg-red-500 text-white border-none rounded-lg px-6 font-bold cursor-pointer disabled:opacity-50">Додати</button>
                            </div>
                        </div>
                    </div>
                </div>, document.body
            )}

            {/* Вибір періоду */}
            <div className="flex bg-[#09090b] rounded-2xl p-1.5 border border-[#27272a]">
                {PERIODS.map(p => (
                    <button key={p.id} onClick={() => setActivePeriod(p.id as any)} className={`flex-1 py-3 text-sm font-black rounded-xl border-none cursor-pointer transition-all ${activePeriod === p.id ? 'text-white shadow-lg' : 'bg-transparent text-[#71717a]'}`} style={{ backgroundColor: activePeriod === p.id ? p.color : 'transparent' }}>
                        {p.label}
                    </button>
                ))}
            </div>

            {/* Додавання виробітку */}
            <div className="bg-[#18181b] p-4 rounded-2xl border transition-colors" style={{ borderColor: `${activeColor}40` }}>
                <h3 className="m-0 mb-3 text-base uppercase font-black" style={{ color: activeColor }}>➕ Додати виробіток</h3>

                <div className="bg-[#09090b] border border-[#3f3f46] rounded-xl p-3 mb-3">
                    <div className="flex gap-2 mb-2 pb-2 border-b border-[#27272a] overflow-x-auto whitespace-nowrap scrollbar-hide">
                        {WORKER_TAGS.map(tag => <button key={tag} onClick={() => setActiveWorkerTag(tag)} className={btnStyle(activeWorkerTag === tag)}>{tag}</button>)}
                    </div>
                    <input type="text" placeholder="🔍 Пошук працівника (напр. Іван)..." className="w-full bg-transparent text-white border-b border-[#27272a] outline-none pb-2 mb-2 text-base" value={searchWorker} onChange={(e) => setSearchWorker(e.target.value)} />
                    <div className="flex gap-2 overflow-x-auto whitespace-nowrap scrollbar-hide pb-1">
                        {filteredWorkers.map((w: any) => (
                            <button key={w.id} onClick={() => setWorkerId(w.id)} className={`px-3 py-2 rounded-lg font-bold border transition-colors ${workerId === w.id ? 'bg-blue-500/10 border-blue-500 text-blue-500' : 'bg-[#18181b] border-[#3f3f46] text-[#a1a1aa]'}`}>
                                {w.full_name}
                            </button>
                        ))}
                    </div>
                </div>

                <div className="bg-[#09090b] border border-[#3f3f46] rounded-xl p-3 mb-3">
                    <div className="flex gap-2 mb-2 pb-2 border-b border-[#27272a] overflow-x-auto whitespace-nowrap scrollbar-hide">
                        {BAT_TAGS.map(tag => <button key={tag} onClick={() => setActiveBatTag(tag)} className={btnStyle(activeBatTag === tag)}>{tag}</button>)}
                    </div>
                    <input type="text" placeholder="🔍 Пошук батареї..." className="w-full bg-transparent text-white border-b border-[#27272a] outline-none pb-2 mb-2 text-base" value={searchBat} onChange={(e) => setSearchBat(e.target.value)}/>
                    <div className="flex gap-2 overflow-x-auto whitespace-nowrap scrollbar-hide pb-1">
                        {filteredBatteries.map((b: any) => (
                            <button key={b.id} onClick={() => setBatteryId(String(b.id))} className={`px-3 py-2 rounded-lg font-bold border transition-colors ${String(batteryId) === String(b.id) ? 'bg-yellow-500/10 border-yellow-500 text-yellow-500' : 'bg-[#18181b] border-[#3f3f46] text-[#a1a1aa]'}`}>
                                {b.name}
                            </button>
                        ))}
                    </div>
                </div>

                <div className="flex gap-2 mb-3 bg-[#09090b] p-1 rounded-xl border border-[#27272a]">
                    {TASK_TYPES.map(t => (
                        <button key={t} onClick={() => setTaskType(t)} className={`flex-1 py-2 rounded-lg border-none font-bold text-sm transition-colors ${taskType === t ? 'bg-blue-500 text-white' : 'bg-transparent text-[#71717a]'}`}>
                            {t}
                        </button>
                    ))}
                </div>

                <div className="flex gap-2">
                    <div className="flex items-center bg-[#09090b] rounded-xl border border-[#3f3f46] flex-1 px-3">
                        <span className="text-[#a1a1aa] font-bold text-sm">К-сть:</span>
                        <input type="number" className="flex-1 w-full bg-transparent border-none text-white text-xl font-black p-3 outline-none text-center" value={amount} onChange={(e) => setAmount(e.target.value)} />
                        <span className="text-[#a1a1aa] font-bold text-sm">шт.</span>
                    </div>
                    <button onClick={handleAdd} disabled={addWorkLogMut.isPending} className="bg-[#10b981] text-white border-none rounded-xl px-6 text-xl font-black cursor-pointer hover:bg-emerald-400 transition-colors disabled:opacity-50">
                        {addWorkLogMut.isPending ? '⏳' : '✅'}
                    </button>
                </div>
            </div>

            {/* СПИСОК */}
            <div className="bg-[#18181b] rounded-2xl p-4 border border-[#27272a]">
                <h3 className="m-0 mb-3 text-sm text-[#a1a1aa] uppercase font-black">📋 ЗАПИСИ ({PERIODS.find(p => p.id === activePeriod)?.label})</h3>
                {aggregatedLogs.length === 0 ? <div className="text-center p-4 text-[#71717a] italic text-sm">Немає записів</div> : (
                    <div className="flex flex-col gap-2">
                        {aggregatedLogs.map((aggLog: any) => (
                            <div key={aggLog.key} onClick={() => setSelectedAggLog(aggLog)} className="flex justify-between items-center bg-[#09090b] p-3 rounded-xl border border-[#27272a] cursor-pointer hover:border-[#3f3f46] transition-colors">
                                <div className="flex flex-col gap-1">
                                    <span className="text-base text-white font-black">{aggLog.worker_name}</span>
                                    <span className="text-[#eab308] text-xs font-bold">{aggLog.battery_name} <span className="text-[#a1a1aa]">| {aggLog.task_type}</span></span>
                                </div>
                                <div className="text-right flex flex-col items-end">
                                    <div className="bg-[#10b981] text-black px-2.5 py-0.5 rounded-lg text-lg font-black">{aggLog.total_good} шт.</div>
                                    {aggLog.total_defect > 0 && <div className="text-red-500 text-[0.7rem] font-bold mt-1">{aggLog.total_defect} брак</div>}
                                </div>
                            </div>
                        ))}
                    </div>
                )}
            </div>
        </div>
    );
}