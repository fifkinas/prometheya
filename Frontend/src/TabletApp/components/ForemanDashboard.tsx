import { useState, useEffect } from 'react';

interface ForemanDashboardProps {
    foremanCode: string;
    workersList: any[];
    activeOrders: any[];
    onLogout: () => void;
}

interface WorkLogItem {
    worker_id: number;
    order_id: number;
    task_type: string;
    amount: number;
}

export default function ForemanDashboard({ foremanCode, workersList, activeOrders, onLogout }: ForemanDashboardProps) {
    const [foremanStep, setForemanStep] = useState<'ATTENDANCE' | 'WORK_LOGS'>('ATTENDANCE');

    // ДОБАВЛЕНО: 'warning' для статуса при отсутствии сети
    const [statusMsg, setStatusMsg] = useState<{ text: string; type: 'success' | 'error' | 'warning' | '' }>({ text: '', type: '' });

    // --- Локальное состояние смены ---
    const [attendance, setAttendance] = useState<Record<number, boolean>>({});
    const [workLogs, setWorkLogs] = useState<WorkLogItem[]>([]);

    // Состояния для формы новой выработки
    const [selectedWorker, setSelectedWorker] = useState<string>('');
    const [selectedOrder, setSelectedOrder] = useState<string>('');
    const [taskType, setTaskType] = useState<string>('Пайка');
    const [taskAmount, setTaskAmount] = useState<string>('1');

    // При первой загрузке ставим всем рабочим "Присутствует"
    useEffect(() => {
        if (workersList.length > 0 && Object.keys(attendance).length === 0) {
            const initialAttendance: Record<number, boolean> = {};
            workersList.forEach(w => initialAttendance[w.id] = true);
            setAttendance(initialAttendance);

            // Ставим дефолтные значения для выпадающих списков
            setSelectedWorker(String(workersList[0].id));
            if (activeOrders.length > 0) setSelectedOrder(String(activeOrders[0].id));
        }
    }, [workersList, activeOrders]);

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
        setTaskAmount('1'); // Сбрасываем количество после добавления
    };

    const removeWorkLog = (indexToRemove: number) => {
        setWorkLogs(prev => prev.filter((_, index) => index !== indexToRemove));
    };

    // Отправка всего пакета на сервер (Транзакция + Offline First)
    const submitShift = async () => {
        setStatusMsg({ text: 'Відправка даних...', type: '' });

        // Формируем payload по схеме SyncShiftRequest
        const payload = {
            shift_date: new Date().toISOString().split('T')[0], // YYYY-MM-DD
            foreman_code: foremanCode,
            attendances: Object.entries(attendance).map(([w_id, is_present]) => ({
                worker_id: parseInt(w_id),
                is_present: is_present
            })),
            work_logs: workLogs
        };

        try {
            const res = await fetch('/api/v1/foreman/sync-shift', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });

            const data = await res.json();

            if (res.ok) {
                setStatusMsg({ text: 'Зміну успішно збережено!', type: 'success' });
                setTimeout(() => {
                    onLogout(); // Выходим после успеха
                }, 3000);
            } else {
                setStatusMsg({ text: data.detail || 'Помилка збереження', type: 'error' });
            }
        } catch (err) {
            // ДОБАВЛЕНО: ОШИБКА СЕТИ (Отвалился Wi-Fi)
            // Достаем старую очередь (если там уже что-то зависло) и добавляем новую смену
            const existingQueue = JSON.parse(localStorage.getItem('pending_shifts') || '[]');
            existingQueue.push(payload);
            localStorage.setItem('pending_shifts', JSON.stringify(existingQueue));

            setStatusMsg({
                text: '📶 Немає інтернет-зв\'язку. Дані збережено на планшеті та будуть відправлені автоматично.',
                type: 'warning'
            });

            // Выпускаем бригадира из панели, данные в безопасности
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
                    // Желтая плашка для статуса 'warning', зеленая для 'success', красная для 'error'
                    backgroundColor: statusMsg.type === 'error' ? 'rgba(239, 68, 68, 0.2)' : statusMsg.type === 'success' ? 'rgba(16, 185, 129, 0.2)' : 'rgba(245, 158, 11, 0.2)',
                    color: statusMsg.type === 'error' ? '#ef4444' : statusMsg.type === 'success' ? '#10b981' : '#f59e0b'
                }}>
                    {statusMsg.text}
                </div>
            )}

            {/* Переключатель вкладок */}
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

            {/* Вкладка 2: ВЫРАБОТКА */}
            {foremanStep === 'WORK_LOGS' && (
                <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '20px' }}>

                    {/* Форма добавления */}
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
                                <select className="kiosk-input" style={{ width: '100%', fontSize: '1.5rem', padding: '15px' }} value={taskType} onChange={e => setTaskType(e.target.value)}>
                                    <option value="Пайка">Пайка</option>
                                    <option value="Сварка">Сварка</option>
                                    <option value="Збірка">Збірка</option>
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

                    {/* Список добавленных логов */}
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
                                Логи виробітку порожні. Додайте першу запис вище.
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