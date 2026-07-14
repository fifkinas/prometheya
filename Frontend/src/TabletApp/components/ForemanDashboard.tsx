import { useState, useEffect } from 'react';
import { openDB } from 'idb';

// ІМПОРТ ЗНАЧЕНЬ
import { TASK_TYPES } from '../../types';
// ІМПОРТ ТИПІВ
import type { WorkerInfo, OrderInfo, WorkLogItem, TaskType } from '../../types';

interface ForemanDashboardProps {
    foremanCode: string;
    workersList: WorkerInfo[];
    activeOrders: OrderInfo[];
    onLogout: () => void;
}

const initDB = async () => {
    return openDB('PrometheyaOfflineDB', 1, {
        upgrade(db) {
            if (!db.objectStoreNames.contains('pending_shifts')) {
                db.createObjectStore('pending_shifts', { keyPath: 'id', autoIncrement: true });
            }
        },
    });
};

export default function ForemanDashboard({
                                             foremanCode,
                                             workersList,
                                             activeOrders,
                                             onLogout
                                         }: ForemanDashboardProps) {

    // =======================================================
    // ЗАХИСТ ВІД ЧОРНОГО ЕКРАНУ (БРОНЯ)
    // Якщо дані ще не прийшли, ставимо порожні масиви замість undefined
    // =======================================================
    const safeWorkers = Array.isArray(workersList) ? workersList : [];
    const safeOrders = Array.isArray(activeOrders) ? activeOrders : [];
    const safeTaskTypes = Array.isArray(TASK_TYPES) ? TASK_TYPES : ['Пайка', 'Сварка', 'Збірка'];

    const [foremanStep, setForemanStep] = useState<'ATTENDANCE' | 'WORK_LOGS'>('ATTENDANCE');
    const [statusMsg, setStatusMsg] = useState<{ text: string; type: 'success' | 'error' | 'warning' | '' }>({ text: '', type: '' });

    // 1. СТЕЙТИ ДЛЯ ЯВКИ ТА ПОШУКУ
    const [searchQuery, setSearchQuery] = useState('');
    const [attendance, setAttendance] = useState<Record<number, { isPresent: boolean, hours: number }>>({});

    // 2. СТЕЙТИ ДЛЯ ВИРОБІТКУ
    const [workLogs, setWorkLogs] = useState<WorkLogItem[]>([]);
    const [selectedWorker, setSelectedWorker] = useState<string>('');
    const [selectedOrder, setSelectedOrder] = useState<string>('');
    const [taskType, setTaskType] = useState<TaskType>('Пайка');
    const [taskAmount, setTaskAmount] = useState<string>('1');

    // Ініціалізація
    useEffect(() => {
        // Використовуємо safeWorkers замість workersList
        if (safeWorkers.length > 0 && Object.keys(attendance).length === 0) {
            const initialAttendance: Record<number, { isPresent: boolean, hours: number }> = {};

            // За замовчуванням всі присутні і мають 8 годин
            safeWorkers.forEach(w => {
                if (w && w.id) {
                    initialAttendance[w.id] = { isPresent: true, hours: 8 };
                }
            });
            setAttendance(initialAttendance);

            if (safeWorkers[0]?.id) setSelectedWorker(String(safeWorkers[0].id));
            if (safeOrders.length > 0 && safeOrders[0]?.id) setSelectedOrder(String(safeOrders[0].id));
        }

        const handleOnline = () => {
            syncOfflineShifts();
        };
        window.addEventListener('online', handleOnline);

        return () => window.removeEventListener('online', handleOnline);
    }, [safeWorkers, safeOrders]); // Залежимо від безпечних масивів

    // ОФЛАЙН СИНХРОНІЗАЦІЯ
    const syncOfflineShifts = async () => {
        const db = await initDB();
        const tx = db.transaction('pending_shifts', 'readwrite');
        const store = tx.objectStore('pending_shifts');
        const allPending = await store.getAll();

        if (allPending.length === 0) return;

        setStatusMsg({ text: '📶 Мережа відновлена! Відправка збережених даних...', type: 'warning' });

        for (const shift of allPending) {
            try {
                const res = await fetch('/api/v1/foreman/sync-shift', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(shift.payload)
                });
                if (res.ok) {
                    await store.delete(shift.id);
                }
            } catch (error) {
                console.error("Офлайн зміна ще чекає на зв'язок", error);
                break;
            }
        }

        const remaining = await db.getAll('pending_shifts');
        if (remaining.length === 0) {
            setStatusMsg({ text: 'Усі офлайн дані успішно синхронізовані!', type: 'success' });
            setTimeout(() => setStatusMsg({ text: '', type: '' }), 3000);
        }
    };

    // КЕРУВАННЯ ЯВКОЮ ТА ГОДИНАМИ
    const toggleAttendance = (workerId: number) => {
        setAttendance(prev => {
            const isCurrentlyPresent = prev[workerId]?.isPresent || false;
            return {
                ...prev,
                [workerId]: {
                    isPresent: !isCurrentlyPresent,
                    hours: !isCurrentlyPresent ? 8 : 0 // Якщо ставимо "присутній", автоматично 8 годин
                }
            };
        });
    };

    const handleHoursChange = (workerId: number, value: string) => {
        const hours = parseInt(value.replace(/\D/g, ''), 10) || 0;
        setAttendance(prev => ({
            ...prev,
            [workerId]: { ...prev[workerId], hours: Math.min(hours, 24) } // Максимум 24 години
        }));
    };

    // ФІЛЬТРАЦІЯ ДЛЯ ЖИВОГО ПОШУКУ (БЕЗПЕЧНА)
    const filteredWorkers = safeWorkers.filter(w => {
        const name = w?.full_name || '';
        return name.toLowerCase().includes(searchQuery.toLowerCase());
    });

    // КЕРУВАННЯ ЛОГАМИ ВИРОБІТКУ
    const addWorkLog = () => {
        if (!selectedWorker || !selectedOrder || !taskAmount) return;
        const newLog: WorkLogItem = {
            worker_id: parseInt(selectedWorker),
            order_id: parseInt(selectedOrder),
            task_type: taskType,
            amount: parseInt(taskAmount)
        };
        setWorkLogs(prev => [newLog, ...prev]);
        setTaskAmount('1');
    };

    const removeWorkLog = (indexToRemove: number) => {
        setWorkLogs(prev => prev.filter((_, index) => index !== indexToRemove));
    };

    // ВІДПРАВКА НА СЕРВЕР
    const submitShift = async () => {
        setStatusMsg({ text: 'Відправка даних...', type: '' });

        const payload = {
            shift_date: new Date().toISOString().split('T')[0],
            foreman_code: foremanCode,
            // Мапимо новий формат явки з годинами
            attendances: Object.entries(attendance).map(([w_id, data]) => ({
                worker_id: parseInt(w_id),
                is_present: data.isPresent,
                hours: data.isPresent ? data.hours : 0
            })),
            work_logs: workLogs
        };

        if (!navigator.onLine) {
            const db = await initDB();
            await db.add('pending_shifts', { payload, timestamp: Date.now() });
            setStatusMsg({ text: '📶 Немає інтернету. Дані збережено на планшеті.', type: 'warning' });
            setTimeout(() => { onLogout(); }, 4000);
            return;
        }

        try {
            const res = await fetch('/api/v1/foreman/sync-shift', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });

            if (res.ok) {
                setStatusMsg({ text: 'Зміну успішно збережено!', type: 'success' });
                setTimeout(() => { onLogout(); }, 3000);
            } else {
                const data = await res.json();
                setStatusMsg({ text: data.detail || 'Помилка збереження', type: 'error' });
            }
        } catch (err) {
            const db = await initDB();
            await db.add('pending_shifts', { payload, timestamp: Date.now() });
            setStatusMsg({ text: '📶 Сервер недоступний. Дані збережено офлайн.', type: 'warning' });
            setTimeout(() => { onLogout(); }, 4000);
        }
    };

    return (
        <div className="screen fade-in-up" style={{ maxWidth: '1000px', width: '100%', padding: '20px' }}>

            {/* ХЕДЕР */}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%', marginBottom: '30px' }}>
                <h1 className="screen-title" style={{ fontSize: '2.5rem', margin: 0 }}>Панель бригадира</h1>
                <button className="btn-primary" style={{ margin: 0, padding: '15px 30px', width: 'auto', fontSize: '1.4rem' }} onClick={submitShift}>
                    💾 ЗБЕРЕГТИ ЗМІНУ
                </button>
            </div>

            {/* ПОВІДОМЛЕННЯ */}
            {statusMsg.text && (
                <div style={{
                    width: '100%', padding: '15px', borderRadius: '15px', marginBottom: '20px', textAlign: 'center', fontSize: '1.4rem', fontWeight: 'bold', border: '1px solid',
                    backgroundColor: statusMsg.type === 'error' ? 'rgba(239, 68, 68, 0.1)' : statusMsg.type === 'success' ? 'rgba(16, 185, 129, 0.1)' : 'rgba(245, 158, 11, 0.1)',
                    borderColor: statusMsg.type === 'error' ? 'rgba(239, 68, 68, 0.3)' : statusMsg.type === 'success' ? 'rgba(16, 185, 129, 0.3)' : 'rgba(245, 158, 11, 0.3)',
                    color: statusMsg.type === 'error' ? '#ef4444' : statusMsg.type === 'success' ? '#10b981' : '#f59e0b'
                }}>
                    {statusMsg.text}
                </div>
            )}

            {/* НАВІГАЦІЯ ВКЛАДОК */}
            <div className="role-grid battery-grid" style={{ marginBottom: '20px', gap: '15px' }}>
                <button
                    className={`role-square ${foremanStep === 'ATTENDANCE' ? 'role-solder' : 'inactive-square'}`}
                    onClick={() => setForemanStep('ATTENDANCE')}
                    style={{ height: '70px', fontSize: '1.5rem', borderRadius: '15px' }}
                >
                    📋 Явка та години
                </button>
                <button
                    className={`role-square ${foremanStep === 'WORK_LOGS' ? 'role-welder' : 'inactive-square'}`}
                    onClick={() => setForemanStep('WORK_LOGS')}
                    style={{ height: '70px', fontSize: '1.5rem', borderRadius: '15px' }}
                >
                    ⚙️ Виробіток за день
                </button>
            </div>

            {/* =======================================================
                ВКЛАДКА 1: ЯВКА, ГОДИНИ ТА ЖИВИЙ ПОШУК
                ======================================================= */}
            {foremanStep === 'ATTENDANCE' && (
                <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '10px' }}>

                    {/* ЖИВИЙ ПОШУК */}
                    <input
                        type="text"
                        className="kiosk-input search-input"
                        placeholder="🔍 Пошук працівника..."
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        style={{ width: '100%', maxWidth: '100%', marginBottom: '15px', fontSize: '1.5rem', textAlign: 'left', paddingLeft: '20px' }}
                    />

                    {/* СПИСОК */}
                    <div style={{ maxHeight: '45vh', overflowY: 'auto', paddingRight: '10px' }}>
                        {filteredWorkers.map(w => {
                            if (!w || !w.id) return null; // Захист від порожніх записів
                            const att = attendance[w.id] || { isPresent: false, hours: 0 };

                            return (
                                <div key={w.id} style={{
                                    display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                                    background: '#18181b', padding: '15px 20px', borderRadius: '15px',
                                    marginBottom: '10px', border: `1px solid ${att.isPresent ? '#f97316' : '#3f3f46'}`,
                                    transition: 'all 0.2s'
                                }}>

                                    {/* ІМ'Я ТА ПОСАДА */}
                                    <div style={{ flex: 1 }}>
                                        <span style={{ fontSize: '1.5rem', fontWeight: 'bold', color: att.isPresent ? '#fff' : '#71717a' }}>
                                            {w.full_name || 'Невідомо'}
                                        </span>
                                        <span style={{ fontSize: '1.1rem', color: att.isPresent ? '#eab308' : '#52525b', marginLeft: '10px', textTransform: 'uppercase' }}>
                                            ({(w as any).specialization || w.system_role || 'worker'})
                                        </span>
                                    </div>

                                    {/* КЕРУВАННЯ (ГОДИНИ + КНОПКА) */}
                                    <div style={{ display: 'flex', alignItems: 'center', gap: '15px' }}>

                                        {att.isPresent && (
                                            <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                                <span style={{ color: '#a1a1aa', fontSize: '1.2rem', textTransform: 'uppercase' }}>Годин:</span>
                                                <input
                                                    type="tel"
                                                    inputMode="numeric"
                                                    className="kiosk-input"
                                                    value={att.hours || ''}
                                                    onChange={(e) => handleHoursChange(w.id, e.target.value)}
                                                    style={{ width: '80px', height: '50px', fontSize: '2rem', padding: '5px' }}
                                                />
                                            </div>
                                        )}

                                        <button
                                            onClick={() => toggleAttendance(w.id)}
                                            style={{
                                                padding: '12px 25px', fontSize: '1.2rem', fontWeight: 'bold', borderRadius: '12px', border: 'none', cursor: 'pointer',
                                                background: att.isPresent ? '#10b981' : '#27272a',
                                                color: att.isPresent ? '#fff' : '#a1a1aa',
                                                transition: 'background 0.2s', width: '150px'
                                            }}
                                        >
                                            {att.isPresent ? 'ПРИСУТНІЙ' : 'ВІДСУТНІЙ'}
                                        </button>
                                    </div>
                                </div>
                            );
                        })}
                        {filteredWorkers.length === 0 && (
                            <div style={{ textAlign: 'center', color: '#71717a', fontSize: '1.5rem', padding: '20px' }}>
                                Працівників не знайдено або дані завантажуються...
                            </div>
                        )}
                    </div>
                </div>
            )}

            {/* =======================================================
                ВКЛАДКА 2: ВИРОБІТОК ЗА ДЕНЬ
                ======================================================= */}
            {foremanStep === 'WORK_LOGS' && (
                <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '20px' }}>

                    {/* ПАНЕЛЬ ДОДАВАННЯ */}
                    <div style={{ background: '#18181b', padding: '25px', borderRadius: '20px', border: '1px solid #27272a' }}>
                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '20px', marginBottom: '20px' }}>
                            <div>
                                <label className="box-label" style={{ display: 'block', textAlign: 'left' }}>Працівник:</label>
                                <select className="kiosk-input" style={{ width: '100%', maxWidth: '100%', fontSize: '1.5rem', padding: '15px', textAlign: 'left' }} value={selectedWorker} onChange={e => setSelectedWorker(e.target.value)}>
                                    {safeWorkers.map(w => <option key={w.id} value={w.id}>{w.full_name}</option>)}
                                </select>
                            </div>
                            <div>
                                <label className="box-label" style={{ display: 'block', textAlign: 'left' }}>Замовлення:</label>
                                <select className="kiosk-input" style={{ width: '100%', maxWidth: '100%', fontSize: '1.5rem', padding: '15px', textAlign: 'left' }} value={selectedOrder} onChange={e => setSelectedOrder(e.target.value)}>
                                    {safeOrders.map(o => <option key={o.id} value={o.id}>{o.order_number}</option>)}
                                </select>
                            </div>
                        </div>

                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr auto', gap: '20px', alignItems: 'end' }}>
                            <div>
                                <label className="box-label" style={{ display: 'block', textAlign: 'left' }}>Тип роботи:</label>
                                <select className="kiosk-input" style={{ width: '100%', maxWidth: '100%', fontSize: '1.5rem', padding: '15px', textAlign: 'left' }} value={taskType} onChange={e => setTaskType(e.target.value as TaskType)}>
                                    {safeTaskTypes.map(type => (
                                        <option key={type} value={type}>{type}</option>
                                    ))}
                                </select>
                            </div>
                            <div>
                                <label className="box-label" style={{ display: 'block', textAlign: 'left' }}>Кількість:</label>
                                <input className="kiosk-input" type="tel" style={{ width: '100%', maxWidth: '100%', fontSize: '1.5rem', padding: '15px' }} value={taskAmount} onChange={e => setTaskAmount(e.target.value.replace(/\D/g, ''))} />
                            </div>
                            <button className="btn-primary" style={{ margin: 0, padding: '15px 30px', height: '62px', maxWidth: '100%' }} onClick={addWorkLog}>
                                + ДОДАТИ
                            </button>
                        </div>
                    </div>

                    {/* СПИСОК ДОДАНИХ ЛОГІВ */}
                    <div style={{ maxHeight: '30vh', overflowY: 'auto', paddingRight: '10px' }}>
                        {workLogs.map((log, idx) => {
                            const workerName = safeWorkers.find(w => w.id === log.worker_id)?.full_name || 'Невідомо';
                            const orderNum = safeOrders.find(o => o.id === log.order_id)?.order_number || 'Невідомо';
                            return (
                                <div key={idx} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '15px 20px', background: '#09090b', borderRadius: '15px', border: '1px dashed #f97316', marginBottom: '10px' }}>
                                    <div>
                                        <div style={{ fontSize: '1.4rem', fontWeight: 'bold', color: '#fff' }}>
                                            {workerName} <span style={{ color: '#eab308' }}>— {log.amount} шт. ({log.task_type})</span>
                                        </div>
                                        <div style={{ fontSize: '1.1rem', color: '#a1a1aa', marginTop: '5px' }}>Замовлення: {orderNum}</div>
                                    </div>
                                    <button onClick={() => removeWorkLog(idx)} style={{ background: 'transparent', border: 'none', color: '#ef4444', fontSize: '2.5rem', cursor: 'pointer', padding: '0 10px' }}>
                                        ×
                                    </button>
                                </div>
                            );
                        })}
                        {workLogs.length === 0 && (
                            <div style={{ textAlign: 'center', color: '#71717a', padding: '20px', fontSize: '1.2rem', border: '1px dashed #3f3f46', borderRadius: '15px' }}>
                                Логи виробітку порожні. Додайте перший запис вище.
                            </div>
                        )}
                    </div>
                </div>
            )}

            {/* ВИХІД */}
            <button className="btn-secondary" style={{ marginTop: '30px', width: '100%', maxWidth: '100%' }} onClick={onLogout}>
                ← Вийти з панелі бригадира
            </button>
        </div>
    );
}