import { useState, useEffect, useMemo } from 'react';
import { createPortal } from 'react-dom';
import type { TaskType } from '@/types';
import { TASK_TYPES } from '@/types';

interface WorkLogsTabProps { state: any; actions: any; }

const PERIODS = [
    { id: 'MORNING', label: '🌅 Ранок (до обіду)', color: '#3b82f6' },
    { id: 'AFTERNOON', label: '☀️ День (після обіду)', color: '#eab308' },
    { id: 'EVENING', label: '🌙 Вечір (додатково)', color: '#8b5cf6' }
] as const;

const BAT_TAGS = ['Всі', 'EVE', 'Samsung', 'Molicel'];
const WORKER_TAGS = ['Всі', 'Пайщик', 'Сварщик', 'Збірка', 'Різноробочий'];

export default function WorkLogsTab({ state, actions }: WorkLogsTabProps) {
    const [activePeriod, setActivePeriod] = useState<'MORNING' | 'AFTERNOON' | 'EVENING'>('MORNING');
    const [dbBatteries, setDbBatteries] = useState<any[]>([]);

    // 🔥 Стейт Працівників
    const [workerId, setWorkerId] = useState<number | ''>('');
    const [searchWorker, setSearchWorker] = useState<string>('');
    const [activeWorkerTag, setActiveWorkerTag] = useState<string>('Всі');

    // 🔥 Стейт Батарей
    const [batteryId, setBatteryId] = useState<string>('');
    const [searchBat, setSearchBat] = useState<string>('');
    const [activeBatTag, setActiveBatTag] = useState<string>('Всі');

    const [taskType, setTaskType] = useState<TaskType | ''>('');
    const [amount, setAmount] = useState<string>('');

    const [selectedAggLog, setSelectedAggLog] = useState<any>(null);
    const [defectAmount, setDefectAmount] = useState('');
    const [isDeleting, setIsDeleting] = useState(false);

    useEffect(() => {
        fetch('/api/v1/foreman/batteries/active', { credentials: 'include' })
            .then(res => res.json()).then(data => setDbBatteries(Array.isArray(data) ? data : []))
            .catch(() => setDbBatteries([]));
    }, []);

    useEffect(() => {
        if (workerId) {
            const worker = state.safeWorkers.find((w: any) => w.id === Number(workerId));
            if (worker) {
                const spec = worker.specialization || '';
                if (spec.includes('solderer')) setTaskType('Пайка');
                else if (spec.includes('welder')) setTaskType('Сварка');
                else if (spec.includes('assembler')) setTaskType('Збірка');
            }
        }
    }, [workerId, state.safeWorkers]);

    useEffect(() => {
        if (batteryId && dbBatteries.length > 0) {
            const bat = dbBatteries.find(b => String(b.id) === String(batteryId));
            if (bat) setAmount(String(bat.norm));
        }
    }, [batteryId, dbBatteries]);

    // 🔥 ФІЛЬТР ПРАЦІВНИКІВ
    const filteredWorkers = useMemo(() => {
        let res = state.safeWorkers;
        if (activeWorkerTag !== 'Всі') {
            const map: Record<string, string> = { 'Пайщик': 'solderer', 'Сварщик': 'welder', 'Збірка': 'assembler', 'Різноробочий': 'handyman' };
            res = res.filter((w: any) => (w.specialization || '').includes(map[activeWorkerTag]));
        }
        if (searchWorker) res = res.filter((w: any) => w.full_name.toLowerCase().includes(searchWorker.toLowerCase()));
        return res;
    }, [state.safeWorkers, searchWorker, activeWorkerTag]);

    // 🔥 ФІЛЬТР БАТАРЕЙ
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
        if (!state.workLogs) return [];
        const phaseLogs = state.workLogs.filter((log: any) => (log.time_period || 'MORNING') === activePeriod);
        const result: Record<string, any> = {};

        phaseLogs.forEach((log: any) => {
            const key = `${log.worker_id}_${log.battery_name}_${log.task_type}`;
            if (!result[key]) {
                const worker = state.safeWorkers?.find((w: any) => w.id === log.worker_id) || { id: log.worker_id, full_name: 'Видалений працівник' };
                result[key] = { key, worker_id: log.worker_id, worker_name: worker.full_name, battery_name: log.battery_name, task_type: log.task_type, total_good: 0, total_defect: 0, history: [] };
            }
            if (log.is_defect) result[key].total_defect += log.amount;
            else result[key].total_good += log.amount;
            result[key].history.push(log);
        });

        return Object.values(result).sort((a: any, b: any) => a.worker_name.localeCompare(b.worker_name));
    }, [state.workLogs, state.safeWorkers, activePeriod]);

    const handleAdd = () => {
        if (!workerId || !batteryId || !taskType || !amount) return actions.showStatus('Заповніть всі поля!', 'error');
        const batName = dbBatteries.find(b => String(b.id) === String(batteryId))?.name || 'Невідомо';
        actions.handleAddLog(Number(workerId), batName, taskType as TaskType, Number(amount), activePeriod, false);

        // AUTO-NEXT
        const currentIndex = filteredWorkers.findIndex((w: any) => w.id === Number(workerId));
        if (currentIndex >= 0 && currentIndex < filteredWorkers.length - 1) setWorkerId(filteredWorkers[currentIndex + 1].id);
        else setWorkerId('');

        setAmount('');
    };

    const handleAddDefect = () => {
        if (!defectAmount || Number(defectAmount) <= 0) return;
        actions.handleAddLog(selectedAggLog.worker_id, selectedAggLog.battery_name, selectedAggLog.task_type, Number(defectAmount), activePeriod, true);
        setDefectAmount(''); setSelectedAggLog(null);
    };

    // 🔥 ФІКС ВИДАЛЕННЯ: Тепер ми чекаємо бекенд
    const handleDelete = async (logId: number) => {
        if (window.confirm('Видалити цей запис?')) {
            setIsDeleting(true);
            await actions.handleDeleteLog(logId);
            setIsDeleting(false);
            setSelectedAggLog(null);
        }
    };

    const activeColor = PERIODS.find(p => p.id === activePeriod)?.color || '#eab308';
    const btnStyle = (isActive: boolean) => ({ padding: '6px 12px', borderRadius: '8px', fontSize: '0.85rem', fontWeight: 'bold', border: 'none', cursor: 'pointer', background: isActive ? '#eab308' : '#27272a', color: isActive ? '#000' : '#a1a1aa' });

    return (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px', width: '100%', animation: 'fadeUp 0.3s ease-out' }}>

            {/* МОДАЛКА БРАКУ ТА ІСТОРІЇ */}
            {selectedAggLog && createPortal(
                <div className="modal-overlay" onClick={() => setSelectedAggLog(null)}>
                    <div className="modal-content" onClick={e => e.stopPropagation()}>
                        <h2 style={{ color: '#fff', fontSize: '1.2rem', marginTop: 0, textTransform: 'uppercase' }}>{selectedAggLog.worker_name}</h2>
                        <div style={{ color: '#eab308', fontWeight: 'bold', marginBottom: '15px' }}>{selectedAggLog.battery_name} ({selectedAggLog.task_type})</div>

                        <div style={{ background: '#09090b', borderRadius: '10px', padding: '10px', marginBottom: '20px', border: '1px solid #27272a', maxHeight: '200px', overflowY: 'auto' }}>
                            <div style={{ fontSize: '0.8rem', color: '#a1a1aa', textTransform: 'uppercase', marginBottom: '10px', fontWeight: 'bold' }}>Історія записів:</div>
                            {selectedAggLog.history.map((log: any) => (
                                <div key={log.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', borderBottom: '1px solid #18181b' }}>
                                    <div style={{ display: 'flex', gap: '10px', alignItems: 'center' }}>
                                        <span style={{ color: log.is_defect ? '#ef4444' : '#10b981', fontWeight: '900', fontSize: '1.1rem' }}>{log.is_defect ? '-' : '+'}{log.amount} шт.</span>
                                        {log.is_defect && <span style={{ background: 'rgba(239,68,68,0.2)', color: '#ef4444', padding: '2px 6px', borderRadius: '4px', fontSize: '0.7rem', fontWeight: 'bold' }}>БРАК</span>}
                                    </div>
                                    <button disabled={isDeleting} onClick={() => handleDelete(log.id)} style={{ background: 'transparent', border: '1px solid #3f3f46', color: '#71717a', borderRadius: '6px', padding: '4px 8px', cursor: isDeleting ? 'not-allowed' : 'pointer' }}>{isDeleting ? '...' : 'Видалити'}</button>
                                </div>
                            ))}
                        </div>

                        <div style={{ background: 'rgba(239, 68, 68, 0.05)', border: '1px solid rgba(239, 68, 68, 0.3)', borderRadius: '10px', padding: '15px' }}>
                            <div style={{ color: '#ef4444', fontWeight: 'bold', marginBottom: '10px', fontSize: '0.9rem', textTransform: 'uppercase' }}>Зафіксувати брак</div>
                            <div style={{ display: 'flex', gap: '10px' }}>
                                <input type="number" className="modal-input" placeholder="Кількість..." value={defectAmount} onChange={e => setDefectAmount(e.target.value)} style={{ borderColor: '#ef4444', fontSize: '1.2rem', textAlign: 'center' }}/>
                                <button onClick={handleAddDefect} style={{ background: '#ef4444', color: '#fff', border: 'none', borderRadius: '8px', padding: '0 20px', fontWeight: 'bold', cursor: 'pointer' }}>Додати</button>
                            </div>
                        </div>
                    </div>
                </div>, document.body
            )}

            <div style={{ display: 'flex', background: '#09090b', borderRadius: '14px', padding: '6px', border: '1px solid #27272a' }}>
                {PERIODS.map(p => <button key={p.id} onClick={() => setActivePeriod(p.id as any)} style={{ flex: 1, padding: '12px 0', fontSize: '0.9rem', fontWeight: '900', borderRadius: '10px', border: 'none', cursor: 'pointer', transition: 'all 0.3s', background: activePeriod === p.id ? p.color : 'transparent', color: activePeriod === p.id ? '#fff' : '#71717a', boxShadow: activePeriod === p.id ? `0 4px 15px ${p.color}40` : 'none' }}>{p.label}</button>)}
            </div>

            <div style={{ background: '#18181b', padding: '15px', borderRadius: '16px', border: `1px solid ${activeColor}40`, transition: '0.3s' }}>
                <h3 style={{ margin: '0 0 10px 0', fontSize: '1rem', color: activeColor, textTransform: 'uppercase' }}>➕ Додати виробіток</h3>

                {/* 🔥 ТУРБО-ПОШУК ПРАЦІВНИКА */}
                <div style={{ background: '#09090b', border: '1px solid #3f3f46', borderRadius: '8px', padding: '10px', marginBottom: '10px' }}>
                    <div style={{ display: 'flex', gap: '6px', marginBottom: '8px', paddingBottom: '8px', borderBottom: '1px solid #27272a', overflowX: 'auto' }}>
                        {WORKER_TAGS.map(tag => <button key={tag} onClick={() => setActiveWorkerTag(tag)} style={btnStyle(activeWorkerTag === tag)}>{tag}</button>)}
                    </div>
                    <input type="text" placeholder="🔍 Пошук працівника (напр. Іван)..." className="modal-input" style={{ border: 'none', borderBottom: '1px solid #27272a', borderRadius: 0, marginBottom: '8px', padding: '6px' }} value={searchWorker} onChange={(e) => setSearchWorker(e.target.value)} />
                    <div style={{ display: 'flex', gap: '6px', overflowX: 'auto', paddingBottom: '4px' }}>
                        {filteredWorkers.map((w: any) => (
                            <button key={w.id} onClick={() => setWorkerId(w.id)} style={{ flexShrink: 0, padding: '8px 12px', borderRadius: '6px', fontWeight: 'bold', cursor: 'pointer', border: '1px solid', background: workerId === w.id ? 'rgba(59, 130, 246, 0.1)' : '#18181b', borderColor: workerId === w.id ? '#3b82f6' : '#3f3f46', color: workerId === w.id ? '#3b82f6' : '#a1a1aa' }}>
                                {w.full_name}
                            </button>
                        ))}
                    </div>
                </div>

                {/* ПОШУК БАТАРЕЇ */}
                <div style={{ background: '#09090b', border: '1px solid #3f3f46', borderRadius: '8px', padding: '10px', marginBottom: '10px' }}>
                    <div style={{ display: 'flex', gap: '6px', marginBottom: '8px', paddingBottom: '8px', borderBottom: '1px solid #27272a', overflowX: 'auto' }}>
                        {BAT_TAGS.map(tag => <button key={tag} onClick={() => setActiveBatTag(tag)} style={btnStyle(activeBatTag === tag)}>{tag}</button>)}
                    </div>
                    <input type="text" placeholder="🔍 Пошук батареї..." className="modal-input" style={{ border: 'none', borderBottom: '1px solid #27272a', borderRadius: 0, marginBottom: '8px', padding: '6px' }} value={searchBat} onChange={(e) => setSearchBat(e.target.value)}/>
                    <div style={{ display: 'flex', gap: '6px', overflowX: 'auto', paddingBottom: '4px' }}>
                        {filteredBatteries.map((b: any) => (
                            <button key={b.id} onClick={() => setBatteryId(String(b.id))} style={{ flexShrink: 0, padding: '8px 12px', borderRadius: '6px', fontWeight: 'bold', cursor: 'pointer', border: '1px solid', background: String(batteryId) === String(b.id) ? 'rgba(234, 179, 8, 0.1)' : '#18181b', borderColor: String(batteryId) === String(b.id) ? '#eab308' : '#3f3f46', color: String(batteryId) === String(b.id) ? '#eab308' : '#a1a1aa' }}>
                                {b.name}
                            </button>
                        ))}
                    </div>
                </div>

                <div style={{ display: 'flex', gap: '8px', marginBottom: '10px', background: '#09090b', padding: '4px', borderRadius: '8px', border: '1px solid #27272a' }}>
                    {TASK_TYPES.map(t => <button key={t} onClick={() => setTaskType(t)} style={{ flex: 1, padding: '8px', borderRadius: '6px', border: 'none', cursor: 'pointer', fontWeight: 'bold', fontSize: '0.9rem', transition: '0.2s', background: taskType === t ? '#60a5fa' : 'transparent', color: taskType === t ? '#fff' : '#71717a' }}>{t}</button>)}
                </div>

                <div style={{ display: 'flex', gap: '8px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', background: '#09090b', borderRadius: '8px', border: '1px solid #3f3f46', flex: 1, padding: '0 10px' }}>
                        <span style={{ color: '#a1a1aa', fontWeight: 'bold', fontSize: '0.9rem' }}>К-сть:</span>
                        <input type="number" style={{ flex: 1, width: '100%', background: 'transparent', border: 'none', color: '#fff', fontSize: '1.2rem', fontWeight: '900', padding: '10px', outline: 'none', textAlign: 'center' }} value={amount} onChange={(e) => setAmount(e.target.value)} />
                        <span style={{ color: '#a1a1aa', fontWeight: 'bold', fontSize: '0.9rem' }}>шт.</span>
                    </div>
                    <button onClick={handleAdd} style={{ background: '#10b981', color: '#fff', border: 'none', borderRadius: '8px', padding: '0 20px', fontSize: '1.1rem', fontWeight: '900', cursor: 'pointer', transition: '0.2s' }}>✅</button>
                </div>
            </div>

            {/* СПИСОК */}
            <div style={{ background: '#18181b', borderRadius: '16px', padding: '15px', border: '1px solid #27272a' }}>
                <h3 style={{ margin: '0 0 10px 0', fontSize: '1rem', color: '#a1a1aa', textTransform: 'uppercase' }}>📋 ЗАПИСИ ({PERIODS.find(p => p.id === activePeriod)?.label})</h3>
                {aggregatedLogs.length === 0 ? <div style={{ textAlign: 'center', padding: '15px', color: '#71717a', fontStyle: 'italic', fontSize: '0.9rem' }}>Немає записів</div> : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                        {aggregatedLogs.map((aggLog: any) => (
                            <div key={aggLog.key} onClick={() => setSelectedAggLog(aggLog)} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: '#09090b', padding: '12px 15px', borderRadius: '10px', border: '1px solid #27272a', cursor: 'pointer', transition: '0.2s' }}>
                                <div style={{ display: 'flex', flexDirection: 'column', gap: '2px' }}>
                                    <span style={{ fontSize: '1rem', color: '#fff', fontWeight: '900' }}>{aggLog.worker_name}</span>
                                    <span style={{ color: '#eab308', fontSize: '0.75rem', fontWeight: 'bold' }}>{aggLog.battery_name} <span style={{color: '#a1a1aa'}}>| {aggLog.task_type}</span></span>
                                </div>
                                <div style={{ textAlign: 'right', display: 'flex', flexDirection: 'column', alignItems: 'flex-end' }}>
                                    <div style={{ background: '#10b981', color: '#000', padding: '2px 8px', borderRadius: '6px', fontSize: '1.1rem', fontWeight: '900' }}>{aggLog.total_good} шт.</div>
                                    {aggLog.total_defect > 0 && <div style={{ color: '#ef4444', fontSize: '0.7rem', fontWeight: 'bold', marginTop: '2px' }}>{aggLog.total_defect} брак</div>}
                                </div>
                            </div>
                        ))}
                    </div>
                )}
            </div>
        </div>
    );
}