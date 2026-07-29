import { useState, useEffect, useMemo } from 'react';
import type { TaskType } from '@/types';
import { TASK_TYPES } from '@/types';
import { BATTERY_TYPES } from '@/config/batteries';

interface WorkLogsTabProps {
    state: any;
    actions: any;
}

const PERIODS = [
    { id: 'MORNING', label: '🌅 Ранок (до обіду)', color: '#3b82f6' },
    { id: 'AFTERNOON', label: '☀️ День (після обіду)', color: '#eab308' },
    { id: 'EVENING', label: '🌙 Вечір (додатково)', color: '#8b5cf6' }
] as const;

export default function WorkLogsTab({ state, actions }: WorkLogsTabProps) {
    const [activePeriod, setActivePeriod] = useState<'MORNING' | 'AFTERNOON' | 'EVENING'>('MORNING');

    // 🔥 ГЛОБАЛЬНА БАТАРЕЯ ЗМІНИ (для авто-підстановки)
    const [globalBatteryId, setGlobalBatteryId] = useState<string>('');

    // Стейти форми
    const [workerId, setWorkerId] = useState<number | ''>('');
    const [batteryId, setBatteryId] = useState<string>('');
    const [taskType, setTaskType] = useState<TaskType | ''>('');
    const [amount, setAmount] = useState<string>('');

    // 1. АВТОПІДСТАНОВКА ГЛОБАЛЬНОЇ БАТАРЕЇ
    useEffect(() => {
        if (globalBatteryId) {
            setBatteryId(globalBatteryId);
        }
    }, [globalBatteryId]);

    // 2. АВТОЗАПОВНЕННЯ ТИПУ РОБОТИ ПРИ ВИБОРІ ПРАЦІВНИКА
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

    // 3. АВТОЗАПОВНЕННЯ НОРМИ ПРИ ВИБОРІ БАТАРЕЇ У ФОРМІ
    useEffect(() => {
        if (batteryId) {
            const bat = BATTERY_TYPES.find(b => b.id === batteryId);
            if (bat) setAmount(String(bat.norm));
        }
    }, [batteryId]);

    // 4. ОБРОБНИК ДОДАВАННЯ
    const handleAdd = (isDefect: boolean) => {
        if (!workerId || !batteryId || !taskType || !amount) {
            actions.showStatus('⚠️ Заповніть всі поля!', 'error');
            return;
        }

        const batName = BATTERY_TYPES.find(b => b.id === batteryId)?.name || 'Невідома батарея';

        actions.handleAddLog(Number(workerId), batName, taskType as TaskType, Number(amount), activePeriod, isDefect);

        // 🔥 СЕНЙОР-ОПТИМІЗАЦІЯ UX: Скидаємо ТІЛЬКИ працівника і кількість.
        // Батарея залишається зафіксованою, щоб бригадир міг швидко набити норму для наступного!
        setAmount('');
        setWorkerId('');
    };

    const handleDelete = (logId: number) => {
        if (window.confirm('Видалити цей запис?')) {
            actions.handleDeleteLog(logId);
        }
    };

    // 🔥 СЕНЙОР-АЛГОРИТМ: Дворівневе групування логів (Посада -> Ім'я працівника)
    const groupedLogs = useMemo(() => {
        if (!state.workLogs) return [];

        const phaseLogs = state.workLogs.filter((log: any) => (log.time_period || 'MORNING') === activePeriod);

        // 1-й рівень: Групуємо за ФАКТИЧНОЮ роботою (Пайка, Сварка, Збірка)
        const byTask: Record<string, Record<number, { worker: any, logs: any[] }>> = {
            'Пайка': {}, 'Сварка': {}, 'Збірка': {}, 'Інше': {}
        };

        phaseLogs.forEach((log: any) => {
            const task = log.task_type;
            const category = byTask[task] ? task : 'Інше';

            // 2-й рівень: Стакаємо логи під одне ім'я працівника
            if (!byTask[category][log.worker_id]) {
                const worker = state.safeWorkers?.find((w: any) => w.id === log.worker_id) || { id: log.worker_id, full_name: 'Невідомий працівник' };
                byTask[category][log.worker_id] = { worker, logs: [] };
            }
            byTask[category][log.worker_id].logs.push(log);
        });

        // Конвертуємо у масив для рендеру і сортуємо імена за алфавітом
        return [
            { category: 'Пайка', color: '#3b82f6', workers: Object.values(byTask['Пайка']).sort((a,b) => a.worker.full_name.localeCompare(b.worker.full_name)) },
            { category: 'Сварка', color: '#eab308', workers: Object.values(byTask['Сварка']).sort((a,b) => a.worker.full_name.localeCompare(b.worker.full_name)) },
            { category: 'Збірка', color: '#10b981', workers: Object.values(byTask['Збірка']).sort((a,b) => a.worker.full_name.localeCompare(b.worker.full_name)) },
            { category: 'Інше', color: '#a1a1aa', workers: Object.values(byTask['Інше']).sort((a,b) => a.worker.full_name.localeCompare(b.worker.full_name)) }
        ].filter(g => g.workers.length > 0); // Прибираємо пусті категорії

    }, [state.workLogs, state.safeWorkers, activePeriod]);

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

            {/* 🔥 ПОЛЕ: ПОТОЧНА БАТАРЕЯ ЗМІНИ */}
            <div style={{ background: '#18181b', padding: '15px 20px', borderRadius: '16px', border: '1px solid #3f3f46', display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <span style={{ color: '#a1a1aa', fontWeight: 'bold', fontSize: '0.9rem', textTransform: 'uppercase' }}>
                    🔋 Поточна батарея (для авто-підстановки):
                </span>
                <select
                    className="kiosk-input"
                    value={globalBatteryId}
                    onChange={(e) => setGlobalBatteryId(e.target.value)}
                    style={{ width: '100%', fontSize: '1.1rem', padding: '14px', border: `1px solid ${globalBatteryId ? '#10b981' : '#3f3f46'}`, color: globalBatteryId ? '#10b981' : '#fff' }}
                >
                    <option value="">-- Без поточної батареї --</option>
                    {BATTERY_TYPES.map((b: any) => (
                        <option key={`global-${b.id}`} value={b.id}>{b.name}</option>
                    ))}
                </select>
            </div>

            {/* ✍️ ФОРМА ДОДАВАННЯ */}
            <div style={{ background: '#18181b', padding: '20px', borderRadius: '20px', border: `1px solid ${activeColor}40`, transition: '0.3s' }}>
                <h3 style={{ margin: '0 0 15px 0', fontSize: '1.2rem', color: activeColor, textTransform: 'uppercase' }}>➕ Додати виробіток</h3>

                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '15px', marginBottom: '15px' }}>
                    <select className="kiosk-input" style={{ width: '100%', fontSize: '1.1rem', padding: '14px', border: '1px solid #3f3f46' }} value={workerId} onChange={(e) => setWorkerId(Number(e.target.value))}>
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

                    <button onClick={() => handleAdd(false)} style={{ background: '#10b981', color: '#fff', border: 'none', borderRadius: '12px', padding: '0 20px', fontSize: '1.1rem', fontWeight: '900', cursor: 'pointer', transition: '0.2s' }}>
                        ✅ Додати
                    </button>
                    <button onClick={() => handleAdd(true)} style={{ background: 'transparent', color: '#ef4444', border: '1px solid #ef4444', borderRadius: '12px', padding: '0 20px', fontSize: '1.1rem', fontWeight: '900', cursor: 'pointer', transition: '0.2s' }}>
                        ❌ Брак
                    </button>
                </div>
            </div>

            {/* 📋 ІДЕАЛЬНО ЗГРУПОВАНИЙ СПИСОК ЛОГІВ */}
            <div style={{ background: '#18181b', borderRadius: '20px', padding: '20px', border: '1px solid #27272a' }}>
                <h3 style={{ margin: '0 0 15px 0', fontSize: '1.1rem', color: '#a1a1aa', textTransform: 'uppercase' }}>
                    Записи ({PERIODS.find(p => p.id === activePeriod)?.label})
                </h3>

                {groupedLogs.length === 0 ? (
                    <div style={{ textAlign: 'center', padding: '20px', color: '#71717a', fontStyle: 'italic' }}>
                        У цій фазі ще немає записів.
                    </div>
                ) : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '25px' }}>
                        {groupedLogs.map(group => (
                            <div key={group.category} style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>

                                {/* 🔥 Заголовок категорії (Пайка, Сварка) */}
                                <div style={{ color: group.color, fontWeight: '900', fontSize: '1.2rem', textTransform: 'uppercase', borderBottom: `2px solid ${group.color}40`, paddingBottom: '8px', marginBottom: '5px' }}>
                                    🛠️ {group.category}
                                </div>

                                {/* 🔥 Працівники в цій категорії */}
                                {group.workers.map(wGroup => (
                                    <div key={wGroup.worker.id} style={{ background: '#09090b', borderRadius: '16px', border: '1px solid #27272a', overflow: 'hidden' }}>

                                        {/* Ім'я працівника (Злите) */}
                                        <div style={{ background: '#18181b', padding: '12px 16px', fontWeight: '900', color: '#fff', fontSize: '1.1rem', borderBottom: '1px solid #27272a' }}>
                                            👤 {wGroup.worker.full_name}
                                        </div>

                                        {/* Всі його батареї в цій категорії */}
                                        <div style={{ padding: '0 16px' }}>
                                            {wGroup.logs.map((log: any, idx: number) => (
                                                <div key={log.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '12px 0', borderBottom: idx === wGroup.logs.length - 1 ? 'none' : '1px solid #27272a' }}>
                                                    <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                                                        <span style={{ color: '#eab308', fontWeight: 'bold', fontSize: '1rem' }}>{log.battery_name}</span>
                                                        {log.is_defect && <span style={{ color: '#ef4444', fontSize: '0.8rem', fontWeight: 'bold' }}>❌ БРАК</span>}
                                                    </div>
                                                    <div style={{ display: 'flex', alignItems: 'center', gap: '15px' }}>
                                                        <div style={{ background: '#27272a', padding: '6px 12px', borderRadius: '8px', fontSize: '1.2rem', fontWeight: '900', color: log.is_defect ? '#ef4444' : '#fff' }}>
                                                            {log.amount} шт
                                                        </div>
                                                        <button
                                                            onClick={() => handleDelete(log.id)}
                                                            style={{ background: 'transparent', color: '#71717a', border: '1px solid #3f3f46', borderRadius: '8px', padding: '8px 12px', cursor: 'pointer', fontWeight: 'bold' }}
                                                        >✕</button>
                                                    </div>
                                                </div>
                                            ))}
                                        </div>
                                    </div>
                                ))}
                            </div>
                        ))}
                    </div>
                )}
            </div>
        </div>
    );
}