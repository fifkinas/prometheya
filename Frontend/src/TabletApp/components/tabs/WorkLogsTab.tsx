import { useState, useEffect, useMemo } from 'react';
import { createPortal } from 'react-dom';
import type { TaskType } from '@/types';
import { TASK_TYPES } from '@/types';

interface WorkLogsTabProps {
    state: any;
    actions: any;
}

const PERIODS = [
    { id: 'MORNING', label: '🌅 Ранок (до обіду)', color: '#3b82f6' },
    { id: 'AFTERNOON', label: '☀️ День (після обіду)', color: '#eab308' },
    { id: 'EVENING', label: '🌙 Вечір (додатково)', color: '#8b5cf6' }
] as const;

const TAGS = ['Всі', 'EVE', 'Samsung', 'Molicel'];

export default function WorkLogsTab({ state, actions }: WorkLogsTabProps) {
    const [activePeriod, setActivePeriod] = useState<'MORNING' | 'AFTERNOON' | 'EVENING'>('MORNING');

    // 🔥 БАТАРЕЇ З БАЗИ ДАНИХ
    const [dbBatteries, setDbBatteries] = useState<any[]>([]);

    // Стейт форми
    const [workerId, setWorkerId] = useState<number | ''>('');
    const [batteryId, setBatteryId] = useState<string>('');
    const [searchBat, setSearchBat] = useState<string>('');
    const [activeTag, setActiveTag] = useState<string>('Всі');
    const [taskType, setTaskType] = useState<TaskType | ''>('');
    const [amount, setAmount] = useState<string>('');

    // Стейт модалки досьє (Історія + Брак)
    const [selectedAggLog, setSelectedAggLog] = useState<any>(null);
    const [defectAmount, setDefectAmount] = useState('');

    // 1. ЗАВАНТАЖЕННЯ БАТАРЕЙ З БЕКЕНДУ
    useEffect(() => {
        fetch('/api/v1/foreman/batteries/active', { credentials: 'include' })
            .then(res => res.json())
            .then(data => setDbBatteries(Array.isArray(data) ? data : []))
            .catch(() => setDbBatteries([]));
    }, []);

    // 2. Авто-підбір типу роботи на основі спеціалізації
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

    // 3. Авто-підбір норми при виборі батареї
    useEffect(() => {
        if (batteryId && dbBatteries.length > 0) {
            const bat = dbBatteries.find(b => String(b.id) === String(batteryId));
            if (bat) setAmount(String(bat.norm));
        }
    }, [batteryId, dbBatteries]);

    // 🔥 ФІЛЬТРАЦІЯ БАТАРЕЙ (Теги + Пошук)
    const filteredBatteries = useMemo(() => {
        let res = dbBatteries;

        // Фільтр по тегах
        if (activeTag !== 'Всі') {
            if (activeTag === 'Samsung') res = res.filter(b => b.name.includes('50S'));
            else if (activeTag === 'Molicel') res = res.filter(b => b.name.includes('P42A'));
            else res = res.filter(b => b.name.includes(activeTag));
        }

        // Текстовий пошук
        if (searchBat) {
            res = res.filter(b => b.name.toLowerCase().includes(searchBat.toLowerCase()));
        }

        return res;
    }, [dbBatteries, searchBat, activeTag]);

    // 🔥 АГРЕГАЦІЯ ЛОГІВ (Усунення "простирадла")
    const aggregatedLogs = useMemo(() => {
        if (!state.workLogs) return [];
        const phaseLogs = state.workLogs.filter((log: any) => (log.time_period || 'MORNING') === activePeriod);

        const result: Record<string, any> = {};

        phaseLogs.forEach((log: any) => {
            const key = `${log.worker_id}_${log.battery_name}_${log.task_type}`;
            if (!result[key]) {
                const worker = state.safeWorkers?.find((w: any) => w.id === log.worker_id) || { id: log.worker_id, full_name: 'Видалений працівник' };
                result[key] = {
                    key,
                    worker_id: log.worker_id,
                    worker_name: worker.full_name,
                    battery_name: log.battery_name,
                    task_type: log.task_type,
                    total_good: 0,
                    total_defect: 0,
                    history: []
                };
            }

            if (log.is_defect) {
                result[key].total_defect += log.amount;
            } else {
                result[key].total_good += log.amount;
            }
            result[key].history.push(log);
        });

        return Object.values(result).sort((a: any, b: any) => a.worker_name.localeCompare(b.worker_name));
    }, [state.workLogs, state.safeWorkers, activePeriod]);

    // 🔥 ДОДАВАННЯ РОБОТИ + AUTO-NEXT
    const handleAdd = () => {
        if (!workerId || !batteryId || !taskType || !amount) {
            actions.showStatus('Заповніть всі поля!', 'error');
            return;
        }

        const batName = dbBatteries.find(b => String(b.id) === String(batteryId))?.name || 'Невідомо';
        actions.handleAddLog(Number(workerId), batName, taskType as TaskType, Number(amount), activePeriod, false);

        // AUTO-NEXT: Знаходимо наступного працівника в списку і перемикаємо на нього
        const currentIndex = state.safeWorkers.findIndex((w: any) => w.id === Number(workerId));
        if (currentIndex >= 0 && currentIndex < state.safeWorkers.length - 1) {
            setWorkerId(state.safeWorkers[currentIndex + 1].id);
        } else {
            setWorkerId('');
        }

        setAmount('');
    };

    // 🔥 ФІКСАЦІЯ БРАКУ (Тільки через модалку)
    const handleAddDefect = () => {
        if (!defectAmount || Number(defectAmount) <= 0) return;
        actions.handleAddLog(selectedAggLog.worker_id, selectedAggLog.battery_name, selectedAggLog.task_type, Number(defectAmount), activePeriod, true);
        setDefectAmount('');
        setSelectedAggLog(null); // Закриваємо модалку
    };

    const handleDelete = (logId: number) => {
        if (window.confirm('Видалити цей запис?')) {
            actions.handleDeleteLog(logId);
            setSelectedAggLog(null);
        }
    };

    const activeColor = PERIODS.find(p => p.id === activePeriod)?.color || '#eab308';

    return (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px', width: '100%', animation: 'fadeUp 0.3s ease-out' }}>

            {/* МОДАЛКА ІСТОРІЇ ТА БРАКУ (ЧЕРЕЗ ПОРТАЛ) */}
            {selectedAggLog && createPortal(
                <div className="modal-overlay" onClick={() => setSelectedAggLog(null)}>
                    <div className="modal-content" onClick={e => e.stopPropagation()}>
                        <h2 style={{ color: '#fff', fontSize: '1.2rem', marginTop: 0, textTransform: 'uppercase' }}>
                            {selectedAggLog.worker_name}
                        </h2>
                        <div style={{ color: '#eab308', fontWeight: 'bold', marginBottom: '15px' }}>
                            {selectedAggLog.battery_name} ({selectedAggLog.task_type})
                        </div>

                        {/* Історія транзакцій */}
                        <div style={{ background: '#09090b', borderRadius: '10px', padding: '10px', marginBottom: '20px', border: '1px solid #27272a', maxHeight: '200px', overflowY: 'auto' }}>
                            <div style={{ fontSize: '0.8rem', color: '#a1a1aa', textTransform: 'uppercase', marginBottom: '10px', fontWeight: 'bold' }}>Історія записів:</div>
                            {selectedAggLog.history.map((log: any) => (
                                <div key={log.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', borderBottom: '1px solid #18181b' }}>
                                    <div style={{ display: 'flex', gap: '10px', alignItems: 'center' }}>
                                        <span style={{ color: log.is_defect ? '#ef4444' : '#10b981', fontWeight: '900', fontSize: '1.1rem' }}>
                                            {log.is_defect ? '-' : '+'}{log.amount} шт.
                                        </span>
                                        {log.is_defect && <span style={{ background: 'rgba(239,68,68,0.2)', color: '#ef4444', padding: '2px 6px', borderRadius: '4px', fontSize: '0.7rem', fontWeight: 'bold' }}>БРАК</span>}
                                    </div>
                                    <button onClick={() => handleDelete(log.id)} style={{ background: 'transparent', border: '1px solid #3f3f46', color: '#71717a', borderRadius: '6px', padding: '4px 8px', cursor: 'pointer' }}>Видалити</button>
                                </div>
                            ))}
                        </div>

                        {/* Блок додавання браку */}
                        <div style={{ background: 'rgba(239, 68, 68, 0.05)', border: '1px solid rgba(239, 68, 68, 0.3)', borderRadius: '10px', padding: '15px' }}>
                            <div style={{ color: '#ef4444', fontWeight: 'bold', marginBottom: '10px', fontSize: '0.9rem', textTransform: 'uppercase' }}>Зафіксувати брак</div>
                            <div style={{ display: 'flex', gap: '10px' }}>
                                <input
                                    type="number"
                                    className="modal-input"
                                    placeholder="Кількість..."
                                    value={defectAmount}
                                    onChange={e => setDefectAmount(e.target.value)}
                                    style={{ borderColor: '#ef4444', fontSize: '1.2rem', textAlign: 'center' }}
                                />
                                <button onClick={handleAddDefect} style={{ background: '#ef4444', color: '#fff', border: 'none', borderRadius: '8px', padding: '0 20px', fontWeight: 'bold', cursor: 'pointer' }}>Додати</button>
                            </div>
                        </div>

                        <button onClick={() => setSelectedAggLog(null)} style={{ width: '100%', padding: '12px', background: 'transparent', border: 'none', color: '#a1a1aa', marginTop: '10px', cursor: 'pointer', fontWeight: 'bold' }}>Закрити</button>
                    </div>
                </div>,
                document.body
            )}

            {/* ПЕРЕМИКАЧ ФАЗ */}
            <div style={{ display: 'flex', background: '#09090b', borderRadius: '14px', padding: '6px', border: '1px solid #27272a' }}>
                {PERIODS.map(p => (
                    <button
                        key={p.id}
                        onClick={() => setActivePeriod(p.id as any)}
                        style={{
                            flex: 1, padding: '12px 0', fontSize: '0.9rem', fontWeight: '900', borderRadius: '10px',
                            border: 'none', cursor: 'pointer', transition: 'all 0.3s',
                            background: activePeriod === p.id ? p.color : 'transparent',
                            color: activePeriod === p.id ? '#fff' : '#71717a',
                            boxShadow: activePeriod === p.id ? `0 4px 15px ${p.color}40` : 'none'
                        }}
                    >
                        {p.label}
                    </button>
                ))}
            </div>

            {/* ФОРМА ВВЕДЕННЯ */}
            <div style={{ background: '#18181b', padding: '20px', borderRadius: '20px', border: `1px solid ${activeColor}40`, transition: '0.3s' }}>
                <h3 style={{ margin: '0 0 15px 0', fontSize: '1.2rem', color: activeColor, textTransform: 'uppercase' }}>➕ Додати виробіток</h3>

                <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '15px' }}>
                    {/* Вибір працівника */}
                    <select className="modal-input" style={{ fontSize: '1.1rem', padding: '14px' }} value={workerId} onChange={(e) => setWorkerId(Number(e.target.value))}>
                        <option value="" disabled>1. Оберіть працівника</option>
                        {state.safeWorkers.map((w: any) => (
                            <option key={w.id} value={w.id}>{w.full_name}</option>
                        ))}
                    </select>

                    {/* Пошук і вибір батареї */}
                    <div style={{ background: '#09090b', border: '1px solid #3f3f46', borderRadius: '10px', padding: '10px' }}>

                        {/* 🔥 ТЕГИ ФІЛЬТРАЦІЇ */}
                        <div style={{ display: 'flex', gap: '8px', marginBottom: '10px', paddingBottom: '10px', borderBottom: '1px solid #27272a', overflowX: 'auto' }}>
                            {TAGS.map(tag => (
                                <button
                                    key={tag}
                                    onClick={() => setActiveTag(tag)}
                                    style={{
                                        padding: '6px 12px', borderRadius: '8px', fontSize: '0.9rem', fontWeight: 'bold', border: 'none', cursor: 'pointer',
                                        background: activeTag === tag ? '#eab308' : '#27272a',
                                        color: activeTag === tag ? '#000' : '#a1a1aa'
                                    }}
                                >
                                    {tag}
                                </button>
                            ))}
                        </div>

                        <input
                            type="text"
                            placeholder="🔍 Пошук батареї (напр. 6s3p)..."
                            className="modal-input"
                            style={{ border: 'none', borderBottom: '1px solid #27272a', borderRadius: 0, marginBottom: '10px' }}
                            value={searchBat}
                            onChange={(e) => setSearchBat(e.target.value)}
                        />
                        <div style={{ display: 'flex', gap: '8px', overflowX: 'auto', paddingBottom: '5px' }}>
                            {filteredBatteries.map((b: any) => (
                                <button
                                    key={b.id}
                                    onClick={() => setBatteryId(String(b.id))}
                                    style={{
                                        flexShrink: 0, padding: '10px 14px', borderRadius: '8px', fontWeight: 'bold', cursor: 'pointer', border: '1px solid',
                                        background: String(batteryId) === String(b.id) ? 'rgba(234, 179, 8, 0.1)' : '#18181b',
                                        borderColor: String(batteryId) === String(b.id) ? '#eab308' : '#3f3f46',
                                        color: String(batteryId) === String(b.id) ? '#eab308' : '#a1a1aa'
                                    }}
                                >
                                    {b.name}
                                </button>
                            ))}
                            {filteredBatteries.length === 0 && <span style={{ color: '#71717a', fontSize: '0.9rem', padding: '5px' }}>Нічого не знайдено</span>}
                        </div>
                    </div>
                </div>

                <div style={{ display: 'flex', gap: '10px', marginBottom: '15px', background: '#09090b', padding: '6px', borderRadius: '12px', border: '1px solid #27272a' }}>
                    {TASK_TYPES.map(t => (
                        <button
                            key={t}
                            onClick={() => setTaskType(t)}
                            style={{
                                flex: 1, padding: '10px', borderRadius: '8px', border: 'none', cursor: 'pointer', fontWeight: 'bold', fontSize: '1rem', transition: '0.2s',
                                background: taskType === t ? '#60a5fa' : 'transparent',
                                color: taskType === t ? '#fff' : '#71717a'
                            }}
                        >
                            {t}
                        </button>
                    ))}
                </div>

                <div style={{ display: 'flex', gap: '10px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', background: '#09090b', borderRadius: '12px', border: '1px solid #3f3f46', flex: 1, padding: '0 15px' }}>
                        <span style={{ color: '#a1a1aa', fontWeight: 'bold' }}>К-сть:</span>
                        <input
                            type="number"
                            style={{ flex: 1, width: '100%', background: 'transparent', border: 'none', color: '#fff', fontSize: '1.4rem', fontWeight: '900', padding: '12px', outline: 'none', textAlign: 'center' }}
                            value={amount}
                            onChange={(e) => setAmount(e.target.value)}
                        />
                        <span style={{ color: '#a1a1aa', fontWeight: 'bold' }}>шт.</span>
                    </div>

                    <button onClick={handleAdd} style={{ background: '#10b981', color: '#fff', border: 'none', borderRadius: '12px', padding: '0 30px', fontSize: '1.2rem', fontWeight: '900', cursor: 'pointer', transition: '0.2s' }}>
                        ✅ Додати
                    </button>
                </div>
            </div>

            {/* АГРЕГОВАНИЙ СПИСОК ЗАПИСІВ */}
            <div style={{ background: '#18181b', borderRadius: '20px', padding: '20px', border: '1px solid #27272a' }}>
                <h3 style={{ margin: '0 0 15px 0', fontSize: '1.1rem', color: '#a1a1aa', textTransform: 'uppercase' }}>
                    📋 ЗАПИСИ ({PERIODS.find(p => p.id === activePeriod)?.label})
                </h3>

                {aggregatedLogs.length === 0 ? (
                    <div style={{ textAlign: 'center', padding: '20px', color: '#71717a', fontStyle: 'italic' }}>
                        Немає записів для цієї фази
                    </div>
                ) : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                        {aggregatedLogs.map((aggLog: any) => (
                            <div
                                key={aggLog.key}
                                onClick={() => setSelectedAggLog(aggLog)}
                                style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: '#09090b', padding: '15px 20px', borderRadius: '12px', border: '1px solid #27272a', cursor: 'pointer', transition: '0.2s' }}
                            >
                                <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                                    <span style={{ fontSize: '1.1rem', color: '#fff', fontWeight: '900' }}>{aggLog.worker_name}</span>
                                    <span style={{ color: '#eab308', fontSize: '0.85rem', fontWeight: 'bold' }}>{aggLog.battery_name} <span style={{color: '#a1a1aa'}}>| {aggLog.task_type}</span></span>
                                </div>
                                <div style={{ textAlign: 'right', display: 'flex', flexDirection: 'column', alignItems: 'flex-end' }}>
                                    <div style={{ background: '#10b981', color: '#000', padding: '4px 10px', borderRadius: '8px', fontSize: '1.2rem', fontWeight: '900' }}>
                                        {aggLog.total_good} шт.
                                    </div>
                                    {aggLog.total_defect > 0 && (
                                        <div style={{ color: '#ef4444', fontSize: '0.8rem', fontWeight: 'bold', marginTop: '4px' }}>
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