import { useState } from 'react';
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
];

export default function WorkLogsTab({ state, actions }: WorkLogsTabProps) {
    const [activePeriod, setActivePeriod] = useState<'MORNING' | 'AFTERNOON' | 'EVENING'>('MORNING');
    const [workerId, setWorkerId] = useState('');
    const [orderId, setOrderId] = useState('');
    const [taskType, setTaskType] = useState<TaskType | ''>('');
    const [amount, setAmount] = useState('');
    const [isDefect, setIsDefect] = useState(false); // 🔥 СТЕЙТ ДЛЯ БРАКУ

    const handleAdd = () => {
        if (!workerId || !orderId || !taskType || !amount) {
            actions.showStatus('⚠️ Заповніть всі поля!', 'error');
            return;
        }
        // 🔥 Передаємо isDefect у хук
        actions.handleAddLog(Number(workerId), Number(orderId), taskType as TaskType, Number(amount), activePeriod, isDefect);
        setAmount('');
    };

    const handleDelete = (logId: number) => {
        if (window.confirm('Видалити цей запис?')) {
            actions.handleDeleteLog(logId);
        }
    };

    const filteredLogs = state.workLogs.filter((log: any) => (log.time_period || 'MORNING') === activePeriod);
    const activeColor = isDefect ? '#ef4444' : (PERIODS.find(p => p.id === activePeriod)?.color || '#eab308');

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
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '15px' }}>
                    <h3 style={{ margin: 0, fontSize: '1.2rem', color: activeColor, textTransform: 'uppercase' }}>➕ Додати виробіток</h3>

                    {/* 🔥 ПЕРЕМИКАЧ: НОРМА / БРАК */}
                    <div style={{ display: 'flex', gap: '5px', background: '#09090b', padding: '4px', borderRadius: '8px', border: '1px solid #27272a' }}>
                        <button
                            onClick={() => setIsDefect(false)}
                            style={{ background: !isDefect ? '#10b981' : 'transparent', color: !isDefect ? '#fff' : '#71717a', border: 'none', borderRadius: '6px', padding: '6px 12px', fontWeight: 'bold', cursor: 'pointer' }}
                        >✅ Норма</button>
                        <button
                            onClick={() => setIsDefect(true)}
                            style={{ background: isDefect ? '#ef4444' : 'transparent', color: isDefect ? '#fff' : '#71717a', border: 'none', borderRadius: '6px', padding: '6px 12px', fontWeight: 'bold', cursor: 'pointer' }}
                        >❌ Брак</button>
                    </div>
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px', marginBottom: '15px' }}>
                    <select className="kiosk-input" style={{ width: '100%', fontSize: '1.1rem', padding: '12px', borderColor: isDefect ? '#ef4444' : '#3f3f46' }} value={workerId} onChange={(e) => setWorkerId(e.target.value)}>
                        <option value="" disabled>Оберіть працівника</option>
                        {state.safeWorkers.map((w: any) => (
                            <option key={w.id} value={w.id}>{w.full_name}</option>
                        ))}
                    </select>

                    <select className="kiosk-input" style={{ width: '100%', fontSize: '1.1rem', padding: '12px', borderColor: isDefect ? '#ef4444' : '#3f3f46' }} value={orderId} onChange={(e) => setOrderId(e.target.value)}>
                        <option value="" disabled>Номер замовлення</option>
                        {state.safeOrders.map((o: any) => (
                            <option key={o.id} value={o.id}>{o.order_number}</option>
                        ))}
                    </select>

                    <select className="kiosk-input" style={{ width: '100%', fontSize: '1.1rem', padding: '12px', borderColor: isDefect ? '#ef4444' : '#3f3f46' }} value={taskType} onChange={(e) => setTaskType(e.target.value as TaskType)}>
                        <option value="" disabled>Тип роботи</option>
                        {TASK_TYPES.map(t => (
                            <option key={t} value={t}>{t}</option>
                        ))}
                    </select>

                    <div style={{ display: 'flex', gap: '10px' }}>
                        <input
                            type="number"
                            className="kiosk-input"
                            style={{ flex: 1, width: 'auto', fontSize: '1.2rem', padding: '12px', borderColor: isDefect ? '#ef4444' : '#3f3f46', color: isDefect ? '#ef4444' : '#fff' }}
                            placeholder="Кількість"
                            value={amount}
                            onChange={(e) => setAmount(e.target.value)}
                        />
                        <button
                            onClick={handleAdd}
                            style={{
                                background: activeColor, color: '#fff', border: 'none', borderRadius: '12px',
                                padding: '0 20px', fontSize: '1.3rem', fontWeight: '900', cursor: 'pointer', transition: '0.2s'
                            }}
                            onMouseDown={e => e.currentTarget.style.transform = 'scale(0.95)'}
                            onMouseUp={e => e.currentTarget.style.transform = 'scale(1)'}
                        >
                            ДОДАТИ
                        </button>
                    </div>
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
                            const order = state.safeOrders.find((o: any) => o.id === log.order_id);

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
                                            <span style={{ color: log.is_defect ? '#ef4444' : PERIODS.find(p => p.id === activePeriod)?.color, fontWeight: 'bold' }}>{log.task_type}</span> • {order ? order.order_number : 'Замовлення ?'}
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
                                        >
                                            ✕
                                        </button>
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