import { useState, useEffect } from 'react';
import type { TaskType } from '@/types';
import { TASK_TYPES } from '@/types';
import { BATTERY_TYPES } from '@/config/batteries'; // 🔥 Підключаємо нашу базу батарей

interface WorkLogsTabProps {
    state: any;
    actions: any;
}

const PERIODS = [
    { id: 'MORNING', label: '🌅 Ранок (до обіду)', color: '#3b82f6' },
    { id: 'AFTERNOON', label: '☀️ День (після обіду)', color: '#eab308' },
    { id: 'EVENING', label: '🌙 Вечір (додатково)', color: '#8b5cf6' }
];

export default function WorkLogsTab({ state, actions }: WorkLogsTabProps) {
    const [activePeriod, setActivePeriod] = useState<'MORNING' | 'AFTERNOON' | 'EVENING'>('MORNING');
    const [workerId, setWorkerId] = useState('');
    const [batteryId, setBatteryId] = useState(''); // 🔥 Тепер це батарея
    const [taskType, setTaskType] = useState<TaskType | ''>('');
    const [amount, setAmount] = useState('');

    // 🔥 АВТОЗАПОВНЕННЯ ТИПУ РОБОТИ ПРИ ВИБОРІ ПРАЦІВНИКА (БЕЗПЕЧНИЙ ВАРІАНТ)
    useEffect(() => {
        if (workerId) {
            const worker = state.safeWorkers.find((w: any) => w.id === Number(workerId));
            if (worker) {
                // 🔥 Якщо спеціальності немає, ставимо пустий рядок, щоб React не крашився
                const spec = worker.specialization || '';

                if (spec.includes('solderer')) setTaskType('Пайка');
                else if (spec.includes('welder')) setTaskType('Сварка');
                else if (spec.includes('assembler')) setTaskType('Збірка');
            }
        }
    }, [workerId, state.safeWorkers]);

    // 🔥 АВТОЗАПОВНЕННЯ НОРМИ ПРИ ВИБОРІ БАТАРЕЇ
    useEffect(() => {
        if (batteryId) {
            const bat = BATTERY_TYPES.find(b => b.id === batteryId);
            if (bat) setAmount(String(bat.norm));
        }
    }, [batteryId]);

    const handleAdd = (isDefect: boolean) => {
        if (!workerId || !batteryId || !taskType || !amount) {
            actions.showStatus('⚠️ Заповніть всі поля!', 'error');
            return;
        }

        const batName = BATTERY_TYPES.find(b => b.id === batteryId)?.name || 'Невідома батарея';

        actions.handleAddLog(Number(workerId), batName, taskType as TaskType, Number(amount), activePeriod, isDefect);
        setAmount('');
        // Скидаємо батарею, щоб бригадир випадково не набив ту саму
        setBatteryId('');
    };

    const handleDelete = (logId: number) => {
        if (window.confirm('Видалити цей запис?')) {
            actions.handleDeleteLog(logId);
        }
    };

    const filteredLogs = state.workLogs.filter((log: any) => (log.time_period || 'MORNING') === activePeriod);
    const activeColor = PERIODS.find(p => p.id === activePeriod)?.color || '#eab308';

    return (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px', width: '100%', animation: 'fadeUp 0.3s ease-out' }}>

            {/* 🕒 ПЕРЕМИКАЧ ФАЗ ДНЯ */}
            <div style={{ display: 'flex', background: '#09090b', borderRadius: '14px', padding: '6px', border: '1px solid #27272a' }}>
                {PERIODS.map(p => (
                    <button
                        key={p.id}
                        onClick={() => setActivePeriod(p.id as any)}
                        style={{
                            flex: 1, padding: '12px 0', fontSize: '1rem', fontWeight: '900', borderRadius: '10px',
                            border: 'none', cursor: 'pointer', transition: 'all 0.3s cubic-bezier(0.16, 1, 0.3, 1)',
                            background: activePeriod === p.id ? p.color : 'transparent',
                            color: activePeriod === p.id ? '#fff' : '#71717a',
                            boxShadow: activePeriod === p.id ? `0 4px 15px ${p.color}40` : 'none'
                        }}
                    >
                        {p.label}
                    </button>
                ))}
            </div>

            {/* ✍️ ФОРМА ДОДАВАННЯ */}
            <div style={{ background: '#18181b', padding: '20px', borderRadius: '20px', border: `1px solid ${activeColor}40`, transition: '0.3s' }}>
                <h3 style={{ margin: '0 0 15px 0', fontSize: '1.2rem', color: activeColor, textTransform: 'uppercase' }}>➕ Додати виробіток</h3>

                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '15px', marginBottom: '15px' }}>
                    <select className="kiosk-input" style={{ width: '100%', fontSize: '1.1rem', padding: '14px', border: '1px solid #3f3f46' }} value={workerId} onChange={(e) => setWorkerId(e.target.value)}>
                        <option value="" disabled>1. Оберіть працівника</option>
                        {state.safeWorkers.map((w: any) => (
                            <option key={w.id} value={w.id}>{w.full_name}</option>
                        ))}
                    </select>

                    <select className="kiosk-input" style={{ width: '100%', fontSize: '1.1rem', padding: '14px', border: '1px solid #3f3f46', color: '#eab308' }} value={batteryId} onChange={(e) => setBatteryId(e.target.value)}>
                        <option value="" disabled>2. Оберіть батарею</option>
                        {BATTERY_TYPES.map((b: any) => (
                            <option key={b.id} value={b.id}>{b.name} (Норма: {b.norm})</option>
                        ))}
                    </select>
                </div>

                {/* 🔥 РОЗУМНІ КНОПКИ ТИПУ РОБОТИ (Замість select) */}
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

                    <button
                        onClick={() => handleAdd(false)}
                        style={{ background: '#10b981', color: '#fff', border: 'none', borderRadius: '12px', padding: '0 20px', fontSize: '1.1rem', fontWeight: '900', cursor: 'pointer', transition: '0.2s' }}
                    >✅ Додати Норму</button>

                    <button
                        onClick={() => handleAdd(true)}
                        style={{ background: 'transparent', color: '#ef4444', border: '1px solid #ef4444', borderRadius: '12px', padding: '0 20px', fontSize: '1.1rem', fontWeight: '900', cursor: 'pointer', transition: '0.2s' }}
                    >❌ Брак</button>
                </div>
            </div>

            {/* 📋 СПИСОК ЛОГІВ */}
            <div style={{ background: '#18181b', borderRadius: '20px', padding: '20px', border: '1px solid #27272a' }}>
                <h3 style={{ margin: '0 0 15px 0', fontSize: '1.1rem', color: '#a1a1aa', textTransform: 'uppercase' }}>
                    Записи ({PERIODS.find(p => p.id === activePeriod)?.label})
                </h3>

                {filteredLogs.length === 0 ? (
                    <div style={{ textAlign: 'center', padding: '20px', color: '#71717a', fontStyle: 'italic' }}>
                        У цій фазі ще немає записів.
                    </div>
                ) : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                        {filteredLogs.map((log: any, idx: number) => {
                            const worker = state.safeWorkers.find((w: any) => w.id === log.worker_id);

                            return (
                                <div key={log.id || `temp-${idx}`} style={{
                                    display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                                    background: log.is_defect ? 'rgba(239, 68, 68, 0.05)' : '#09090b',
                                    padding: '12px 16px', borderRadius: '12px',
                                    borderLeft: `4px solid ${log.is_defect ? '#ef4444' : PERIODS.find(p => p.id === activePeriod)?.color}`
                                }}>
                                    <div>
                                        <div style={{ fontWeight: '900', fontSize: '1.1rem', color: log.is_defect ? '#ef4444' : '#fff', marginBottom: '4px' }}>
                                            {worker ? worker.full_name : 'Невідомо'} {log.is_defect && '(БРАК)'}
                                        </div>
                                        <div style={{ fontSize: '0.9rem', color: '#a1a1aa' }}>
                                            <span style={{ color: log.is_defect ? '#ef4444' : PERIODS.find(p => p.id === activePeriod)?.color, fontWeight: 'bold' }}>{log.task_type}</span> • <span style={{color: '#eab308'}}>{log.battery_name}</span>
                                        </div>
                                    </div>
                                    <div style={{ display: 'flex', alignItems: 'center', gap: '15px' }}>
                                        <div style={{ background: '#27272a', padding: '6px 12px', borderRadius: '8px', fontSize: '1.2rem', fontWeight: '900', color: log.is_defect ? '#ef4444' : '#fff' }}>
                                            {log.amount} шт
                                        </div>
                                        <button
                                            onClick={() => handleDelete(log.id)}
                                            style={{
                                                background: 'transparent', color: '#71717a', border: '1px solid #3f3f46',
                                                borderRadius: '8px', padding: '8px 12px', cursor: 'pointer', fontWeight: 'bold'
                                            }}
                                        >✕</button>
                                    </div>
                                </div>
                            );
                        })}
                    </div>
                )}
            </div>
        </div>
    );
}