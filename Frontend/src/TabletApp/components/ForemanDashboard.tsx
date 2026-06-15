import { useState, useEffect } from 'react';
import { openDB } from 'idb';
// Вкажи правильний шлях до твого файлу types.ts (залежить від структури папок)
import { WorkerInfo, OrderInfo, WorkLogItem, TaskType } from '../../types';

interface ForemanDashboardProps {
    foremanCode: string;
    workersList: WorkerInfo[];
    activeOrders: OrderInfo[];
    onLogout: () => void;
}

// Ініціалізація IndexedDB для надійного збереження даних без інтернету
const initDB = async () => {
    return openDB('PrometheyaOfflineDB', 1, {
        upgrade(db) {
            if (!db.objectStoreNames.contains('pending_shifts')) {
                db.createObjectStore('pending_shifts', { keyPath: 'id', autoIncrement: true });
            }
        },
    });
};

export default function ForemanDashboard({ foremanCode, workersList, activeOrders, onLogout }: ForemanDashboardProps) {
    const [foremanStep, setForemanStep] = useState<'ATTENDANCE' | 'WORK_LOGS'>('ATTENDANCE');
    const [statusMsg, setStatusMsg] = useState<{ text: string; type: 'success' | 'error' | 'warning' | '' }>({ text: '', type: '' });

    // --- Локальний стан зміни ---
    const [attendance, setAttendance] = useState<Record<number, boolean>>({});
    const [workLogs, setWorkLogs] = useState<WorkLogItem[]>([]);

    // Стани для форми нового виробітку
    const [selectedWorker, setSelectedWorker] = useState<string>('');
    const [selectedOrder, setSelectedOrder] = useState<string>('');

    // Використовуємо суворий Enum замість звичайного рядка
    const [taskType, setTaskType] = useState<TaskType>(TaskType.SOLDERING);
    const [taskAmount, setTaskAmount] = useState<string>('1');

    // При першому завантаженні ставимо всім робітникам "Присутній"
    useEffect(() => {
        if (workersList.length > 0 && Object.keys(attendance).length === 0) {
            const initialAttendance: Record<number, boolean> = {};
            workersList.forEach(w => initialAttendance[w.id] = true);
            setAttendance(initialAttendance);

            // Ставимо дефолтні значення для випадаючих списків
            setSelectedWorker(String(workersList[0].id));
            if (activeOrders.length > 0) setSelectedOrder(String(activeOrders[0].id));
        }

        // Слухач відновлення мережі (Background Sync)
        const handleOnline = () => {
            syncOfflineShifts();
        };
        window.addEventListener('online', handleOnline);

        return () => window.removeEventListener('online', handleOnline);
    }, [workersList, activeOrders]);

    // Фонова відправка накопичених змін при появі інтернету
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
                    await store.delete(shift.id); // Видаляємо успішно відправлену зміну з офлайн-бази
                }
            } catch (error) {
                console.error("Офлайн зміна ще чекає на зв'язок", error);
                break; // Якщо знову впало, перериваємо цикл
            }
        }

        const remaining = await db.getAll('pending_shifts');
        if (remaining.length === 0) {
            setStatusMsg({ text: 'Усі офлайн дані успішно синхронізовані!', type: 'success' });
            setTimeout(() => setStatusMsg({ text: '', type: '' }), 3000);
        }
    };

    const toggleAttendance = (workerId: number) => {
        setAttendance(prev => ({ ...prev, [workerId]: !prev[workerId] }));
    };

    const addWorkLog = () => {
        if (!selectedWorker || !selectedOrder || !taskAmount) return;

        const newLog: WorkLogItem = {
            worker_id: parseInt(selectedWorker),
            order_id: parseInt(selectedOrder),
            task_type: taskType,
            amount: parseInt(taskAmount)
        };

        setWorkLogs(prev => [newLog, ...prev]);
        setTaskAmount('1'); // Скидаємо кількість після додавання
    };

    const removeWorkLog = (indexToRemove: number) => {
        setWorkLogs(prev => prev.filter((_, index) => index !== indexToRemove));
    };

    // Відправка всього пакету на сервер (Транзакція + Offline First)
    const submitShift = async () => {
        setStatusMsg({ text: 'Відправка даних...', type: '' });

        const payload = {
            shift_date: new Date().toISOString().split('T')[0], // YYYY-MM-DD
            foreman_code: foremanCode,
            attendances: Object.entries(attendance).map(([w_id, is_present]) => ({
                worker_id: parseInt(w_id),
                is_present: is_present
            })),
            work_logs: workLogs
        };

        // ПЕРЕВІРКА: Якщо немає інтернету — одразу в IndexedDB
        if (!navigator.onLine) {
            const db = await initDB();
            await db.add('pending_shifts', { payload, timestamp: Date.now() });

            setStatusMsg({
                text: '📶 Немає інтернет-зв\'язку. Дані надійно збережено на планшеті та будуть відправлені автоматично.',
                type: 'warning'
            });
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
                setTimeout(() => {
                    onLogout(); // Виходимо після успіху
                }, 3000);
            } else {
                const data = await res.json();
                setStatusMsg({ text: data.detail || 'Помилка збереження', type: 'error' });
            }
        } catch (err) {
            // ПОМИЛКА МЕРЕЖІ: Зберігаємо у внутрішню базу IndexedDB
            const db = await initDB();
            await db.add('pending_shifts', { payload, timestamp: Date.now() });

            setStatusMsg({
                text: '📶 Немає інтернет-зв\'язку. Дані збережено на планшеті та будуть відправлені автоматично.',
                type: 'warning'
            });

            // Випускаємо бригадира з панелі, дані в безпеці
            setTimeout(() => {
                onLogout();
            }, 4000);
        }
    };

    return (
        <div className="screen" style={{ maxWidth: '1000px', width: '100%', padding: '20px' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%', marginBottom: '30px' }}>
                <h1 className="screen-title" style={{ fontSize: '2.5rem', margin: 0 }}>Управління зміною</h1>
                <button className="btn-primary" style={{ margin: 0, padding: '15px 30px', width: 'auto', fontSize: '1.4rem' }} onClick={submitShift}>
                    💾 ЗБЕРЕГТИ ЗМІНУ
                </button>
            </div>

            {statusMsg.text && (
                <div style={{
                    width: '100%', padding: '15px', borderRadius: '15px', marginBottom: '20px', textAlign: 'center', fontSize: '1.4rem', fontWeight: 'bold',
                    backgroundColor: statusMsg.type === 'error' ? 'rgba(239, 68, 68, 0.2)' : statusMsg.type === 'success' ? 'rgba(16, 185, 129, 0.2)' : 'rgba(245, 158, 11, 0.2)',
                    color: statusMsg.type === 'error' ? '#ef4444' : statusMsg.type === 'success' ? '#10b981' : '#f59e0b'
                }}>
                    {statusMsg.text}
                </div>
            )}

            {/* Перемикач вкладок */}
            <div className="role-grid battery-grid" style={{ marginBottom: '20px', gap: '15px' }}>
                <button
                    className={`role-square ${foremanStep === 'ATTENDANCE' ? 'role-solder' : 'inactive-square'}`}
                    onClick={() => setForemanStep('ATTENDANCE')}
                    style={{ height: '70px', fontSize: '1.5rem', borderRadius: '15px' }}
                >
                    📋 Явка співробітників
                </button>
                <button
                    className={`role-square ${foremanStep === 'WORK_LOGS' ? 'role-welder' : 'inactive-square'}`}
                    onClick={() => setForemanStep('WORK_LOGS')}
                    style={{ height: '70px', fontSize: '1.5rem', borderRadius: '15px' }}
                >
                    ⚙️ Виробіток за день
                </button>
            </div>

            {/* Вкладка 1: ЯВКА */}
            {foremanStep === 'ATTENDANCE' && (
                <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '10px', maxHeight: '50vh', overflowY: 'auto', paddingRight: '10px' }}>
                    {workersList.map(worker => (
                        <div key={worker.id} onClick={() => toggleAttendance(worker.id)} style={{
                            display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                            padding: '20px 30px', background: '#18181b', borderRadius: '20px', border: `2px solid ${attendance[worker.id] ? '#10b981' : '#3f3f46'}`,
                            cursor: 'pointer', transition: 'all 0.2s'
                        }}>
                            <span style={{ fontSize: '1.8rem', fontWeight: 'bold', color: attendance[worker.id] ? '#fff' : '#71717a' }}>
                                {worker.full_name} ({worker.system_role})
                            </span>
                            <div style={{
                                padding: '10px 20px', borderRadius: '10px', fontSize: '1.4rem', fontWeight: 'bold',
                                background: attendance[worker.id] ? 'rgba(16, 185, 129, 0.2)' : 'rgba(239, 68, 68, 0.2)',
                                color: attendance[worker.id] ? '#10b981' : '#ef4444'
                            }}>
                                {attendance[worker.id] ? 'ПРИСУТНІЙ' : 'ВІДСУТНІЙ'}
                            </div>
                        </div>
                    ))}
                </div>
            )}

            {/* Вкладка 2: ВИРОБІТОК */}
            {foremanStep === 'WORK_LOGS' && (
                <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '20px' }}>

                    {/* Форма додавання */}
                    <div style={{ background: '#18181b', padding: '25px', borderRadius: '20px', border: '1px solid #27272a' }}>
                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '20px', marginBottom: '20px' }}>
                            <div>
                                <label style={{ display: 'block', color: '#a1a1aa', marginBottom: '10px', fontSize: '1.2rem' }}>Працівник:</label>
                                <select className="kiosk-input" style={{ width: '100%', fontSize: '1.5rem', padding: '15px' }} value={selectedWorker} onChange={e => setSelectedWorker(e.target.value)}>
                                    {workersList.map(w => <option key={w.id} value={w.id}>{w.full_name}</option>)}
                                </select>
                            </div>
                            <div>
                                <label style={{ display: 'block', color: '#a1a1aa', marginBottom: '10px', fontSize: '1.2rem' }}>Замовлення:</label>
                                <select className="kiosk-input" style={{ width: '100%', fontSize: '1.5rem', padding: '15px' }} value={selectedOrder} onChange={e => setSelectedOrder(e.target.value)}>
                                    {activeOrders.map(o => <option key={o.id} value={o.id}>{o.order_number}</option>)}
                                </select>
                            </div>
                        </div>

                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr auto', gap: '20px', alignItems: 'end' }}>
                            <div>
                                <label style={{ display: 'block', color: '#a1a1aa', marginBottom: '10px', fontSize: '1.2rem' }}>Тип роботи:</label>
                                {/* Автоматичний рендер опцій із суворого Enum */}
                                <select className="kiosk-input" style={{ width: '100%', fontSize: '1.5rem', padding: '15px' }} value={taskType} onChange={e => setTaskType(e.target.value as TaskType)}>
                                    {Object.values(TaskType).map(type => (
                                        <option key={type} value={type}>{type}</option>
                                    ))}
                                </select>
                            </div>
                            <div>
                                <label style={{ display: 'block', color: '#a1a1aa', marginBottom: '10px', fontSize: '1.2rem' }}>Кількість:</label>
                                <input className="kiosk-input" type="tel" style={{ width: '100%', fontSize: '1.5rem', padding: '15px' }} value={taskAmount} onChange={e => setTaskAmount(e.target.value.replace(/\D/g, ''))} />
                            </div>
                            <button className="btn-primary" style={{ margin: 0, padding: '15px 30px', height: '62px' }} onClick={addWorkLog}>
                                + ДОДАТИ
                            </button>
                        </div>
                    </div>

                    {/* Список доданих логів */}
                    <div style={{ maxHeight: '30vh', overflowY: 'auto' }}>
                        {workLogs.map((log, idx) => {
                            const workerName = workersList.find(w => w.id === log.worker_id)?.full_name || 'Невідомо';
                            const orderNum = activeOrders.find(o => o.id === log.order_id)?.order_number || 'Невідомо';
                            return (
                                <div key={idx} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '15px 20px', background: '#09090b', borderRadius: '15px', border: '1px solid #27272a', marginBottom: '10px' }}>
                                    <div>
                                        <div style={{ fontSize: '1.4rem', fontWeight: 'bold', color: '#fff' }}>{workerName} — {log.amount} шт. ({log.task_type})</div>
                                        <div style={{ fontSize: '1.1rem', color: '#a1a1aa' }}>Замовлення: {orderNum}</div>
                                    </div>
                                    <button onClick={() => removeWorkLog(idx)} style={{ background: 'transparent', border: 'none', color: '#ef4444', fontSize: '2rem', cursor: 'pointer' }}>
                                        ×
                                    </button>
                                </div>
                            );
                        })}
                        {workLogs.length === 0 && (
                            <div style={{ textAlign: 'center', color: '#71717a', padding: '20px', fontSize: '1.2rem' }}>
                                Логи виробітку порожні. Додайте перший запис вище.
                            </div>
                        )}
                    </div>
                </div>
            )}

            <button className="btn-secondary" style={{ marginTop: '20px', width: '100%' }} onClick={onLogout}>
                Скасувати та вийти
            </button>
        </div>
    );
}