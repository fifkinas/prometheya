import { useState, useEffect, useMemo } from 'react';

// ІМПОРТ ЗНАЧЕНЬ ТА ТИПІВ
import { TASK_TYPES } from '../../types';
import type { WorkerInfo, OrderInfo, WorkLogItem, TaskType } from '../../types';

interface ForemanDashboardProps {
    foremanCode: string;
    workersList: WorkerInfo[];
    activeOrders: OrderInfo[];
    onLogout: () => void;
}

// 🧠 РОЗУМНИЙ ПЕРЕКЛАДАЧ СПЕЦІАЛІЗАЦІЙ
const getWorkerSpec = (w: any): string => {
    if (!w) return 'Інше';
    const spec = w.specialization || w.system_role || 'worker';
    if (spec === 'welder') return 'Сварщик';
    if (spec === 'solderer') return 'Пайщик';
    if (spec === 'worker') return 'Різноробочий';
    if (spec === 'sub_admin' || spec === 'super_admin') return 'Керівництво';
    return spec.toUpperCase();
};

export default function ForemanDashboard({
                                             workersList,
                                             activeOrders,
                                             onLogout
                                         }: ForemanDashboardProps) {

    const [currentShiftId, setCurrentShiftId] = useState<number | null>(null);
    const [shiftStatus, setShiftStatus] = useState<'draft' | 'closed'>('draft');

    // 🔥 СТЕЙТ ДЛЯ МОДАЛКИ (Початкова відправка АБО Перезапис)
    const [modalConfig, setModalConfig] = useState<{show: boolean, type: 'initial' | 'overwrite'}>({ show: false, type: 'initial' });

    const [localWorkers, setLocalWorkers] = useState<WorkerInfo[]>(Array.isArray(workersList) ? workersList : []);
    const [localOrders, setLocalOrders] = useState<OrderInfo[]>(Array.isArray(activeOrders) ? activeOrders : []);
    const safeTaskTypes = Array.isArray(TASK_TYPES) ? TASK_TYPES : ['Пайка', 'Сварка', 'Збірка'];

    const [foremanStep, setForemanStep] = useState<'ATTENDANCE' | 'WORK_LOGS'>('ATTENDANCE');
    const [statusMsg, setStatusMsg] = useState<{ text: string; type: 'success' | 'error' | 'warning' | '' }>({ text: '', type: '' });

    const [searchQuery, setSearchQuery] = useState('');
    const [attendance, setAttendance] = useState<Record<number, { isPresent: boolean, hours: number | string }>>({});
    const [attendanceFetched, setAttendanceFetched] = useState(false);

    // Фільтри спеціалізацій та присутності
    const [activeFilters, setActiveFilters] = useState<Record<string, boolean>>({});
    const [attFilter, setAttFilter] = useState<'ALL' | 'PRESENT' | 'ABSENT'>('ALL');

    const [workLogs, setWorkLogs] = useState<(WorkLogItem & { id?: number })[]>([]);
    const [selectedWorker, setSelectedWorker] = useState<string>('');
    const [selectedOrder, setSelectedOrder] = useState<string>('');
    const [taskType, setTaskType] = useState<TaskType>('Пайка');
    const [taskAmount, setTaskAmount] = useState<string>('1');

    // =======================================================
    // 1. ЗАВАНТАЖЕННЯ: ПРАЦІВНИКИ ТА ЗАМОВЛЕННЯ
    // =======================================================
    useEffect(() => {
        if (!Array.isArray(workersList) || workersList.length === 0) {
            fetch('/api/v1/foreman/workers', { credentials: 'include' })
                .then(res => res.ok ? res.json() : [])
                .then((data: any) => setLocalWorkers(Array.isArray(data) ? data : []))
                .catch(() => setLocalWorkers([]));
        } else {
            setLocalWorkers(workersList);
        }

        if (!Array.isArray(activeOrders) || activeOrders.length === 0) {
            fetch('/api/v1/foreman/orders/active', { credentials: 'include' })
                .then(res => res.ok ? res.json() : [])
                .then((data: any) => setLocalOrders(Array.isArray(data) ? data : []))
                .catch(() => setLocalOrders([]));
        } else {
            setLocalOrders(activeOrders);
        }
    }, [workersList, activeOrders]);

    // =======================================================
    // 2. ЗАВАНТАЖЕННЯ: ХМАРНА ЧЕРНЕТКА (АБСОЛЮТНА СИНХРОНІЗАЦІЯ)
    // =======================================================
    useEffect(() => {
        fetch(`/api/v1/foreman/shift/current?t=${Date.now()}`, { credentials: 'include' })
            .then(res => res.ok ? res.json() : {})
            .then((data: any) => {
                if (data.status === 'success') {
                    setCurrentShiftId(data.shift_id);
                    setShiftStatus(data.shift_status || 'draft');

                    const cloudAtt: Record<number, { isPresent: boolean, hours: number | string }> = {};
                    if (Array.isArray(data.attendances)) {
                        data.attendances.forEach((a: any) => {
                            cloudAtt[a.worker_id] = { isPresent: a.is_present, hours: a.hours };
                        });
                    }
                    setAttendance(cloudAtt);
                    setAttendanceFetched(true);

                    if (Array.isArray(data.work_logs)) {
                        setWorkLogs(data.work_logs);
                    }
                } else {
                    setAttendanceFetched(true);
                }
            })
            .catch(err => {
                console.error("Помилка завантаження чернетки:", err);
                setAttendanceFetched(true);
            });
    }, []);

    // =======================================================
    // 3. ІНІЦІАЛІЗАЦІЯ ФІЛЬТРІВ (БЕЗ ПЕРЕЗАПИСУ СТАТУСІВ)
    // =======================================================
    useEffect(() => {
        const safeWorkers = Array.isArray(localWorkers) ? localWorkers : [];
        if (safeWorkers.length > 0 && attendanceFetched) {
            const initialFilters: Record<string, boolean> = {};

            safeWorkers.forEach(w => {
                if (w) initialFilters[getWorkerSpec(w)] = true;
            });

            setActiveFilters(prev => ({ ...initialFilters, ...prev }));

            if (safeWorkers[0]?.id && !selectedWorker) {
                setSelectedWorker(String(safeWorkers[0].id));
            }
            const safeOrders = Array.isArray(localOrders) ? localOrders : [];
            if (safeOrders.length > 0 && safeOrders[0]?.id && !selectedOrder) {
                setSelectedOrder(String(safeOrders[0].id));
            }
        }
    }, [localWorkers, localOrders, attendanceFetched, selectedWorker, selectedOrder]);

    // =======================================================
    // МИТТЄВА СИНХРОНІЗАЦІЯ (МІКРО-ЗАПИТИ В БАЗУ)
    // =======================================================
    const toggleAttendance = async (workerId: number) => {
        const isCurrentlyPresent = attendance[workerId]?.isPresent || false;
        const newIsPresent = !isCurrentlyPresent;
        const newHours = newIsPresent ? 8 : 1;

        setAttendance(prev => ({ ...prev, [workerId]: { isPresent: newIsPresent, hours: newHours } }));

        if (currentShiftId) {
            try {
                await fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${workerId}`, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    credentials: 'include',
                    body: JSON.stringify({ is_present: newIsPresent, hours: newHours })
                });
                setShiftStatus('draft');
            } catch (e) { console.error("Помилка синхронізації явки"); }
        }
    };

    const handleHoursChange = (workerId: number, value: string) => {
        if (value === '') {
            setAttendance(prev => ({ ...prev, [workerId]: { ...prev[workerId], hours: '' } }));
            return;
        }
        const parsed = Math.min(parseInt(value.replace(/\D/g, ''), 10), 24);
        setAttendance(prev => ({ ...prev, [workerId]: { ...prev[workerId], hours: parsed } }));
    };

    const handleHoursBlur = async (workerId: number) => {
        let finalHours = attendance[workerId].hours;
        if (finalHours === '' || finalHours === 0 || finalHours === '0') {
            finalHours = 1;
            setAttendance(prev => ({ ...prev, [workerId]: { ...prev[workerId], hours: 1 } }));
        }

        if (currentShiftId && attendance[workerId].isPresent) {
            try {
                await fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${workerId}`, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    credentials: 'include',
                    body: JSON.stringify({ is_present: true, hours: finalHours })
                });
                setShiftStatus('draft');
            } catch (e) { console.error("Помилка синхронізації годин"); }
        }
    };

    const addWorkLog = async () => {
        if (!selectedWorker || !selectedOrder || !taskAmount || !currentShiftId) return;

        const newLogPayload = {
            worker_id: parseInt(selectedWorker),
            order_id: parseInt(selectedOrder),
            task_type: taskType,
            amount: parseInt(taskAmount)
        };

        try {
            const res = await fetch(`/api/v1/foreman/shift/${currentShiftId}/log`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify(newLogPayload)
            });
            const data = await res.json();

            if (data.status === 'success') {
                setWorkLogs(prev => [{ ...newLogPayload, id: data.log_id }, ...prev]);
                setTaskAmount('1');
                setShiftStatus('draft');
            }
        } catch (e) {
            setStatusMsg({ text: '❌ Помилка збереження виробітку', type: 'error' });
        }
    };

    const removeWorkLog = async (logId: number | undefined, indexToRemove: number) => {
        setWorkLogs(prev => prev.filter((_, index) => index !== indexToRemove));

        if (logId) {
            try {
                await fetch(`/api/v1/foreman/shift/log/${logId}`, {
                    method: 'DELETE',
                    credentials: 'include'
                });
                setShiftStatus('draft');
            } catch (e) { console.error("Помилка видалення"); }
        }
    };

    // =======================================================
    // ЗАКРИТТЯ ЗМІНИ ТА ПОПЕРЕДЖЕННЯ
    // =======================================================
    const handleSaveClick = () => {
        if (!currentShiftId) {
            setStatusMsg({ text: '❌ Помилка: Немає активної зміни. Оновіть сторінку.', type: 'error' });
            return;
        }
        if (shiftStatus === 'closed') {
            setModalConfig({ show: true, type: 'overwrite' });
        } else {
            setModalConfig({ show: true, type: 'initial' });
        }
    };

    const executeCloseShift = async () => {
        if (!currentShiftId) return;

        // 1. Миттєво ховаємо модалку, щоб кнопка не "зависала"
        setModalConfig({ show: false, type: 'initial' });

        // 2. Виводимо статус загрузки
        setStatusMsg({ text: '⏳ Зберігаємо в Базу та вивантажуємо на Google Drive...', type: 'warning' });

        try {
            const res = await fetch(`/api/v1/foreman/shift/${currentShiftId}/close`, {
                method: 'POST',
                credentials: 'include'
            });
            const data = await res.json();

            // 3. Обробляємо відповідь сервера (Синхронно)
            if (res.ok && data.status === 'success') {
                setShiftStatus('closed');
                setStatusMsg({ text: '✅ УСПІШНО! Звіт надійно збережено в БД та на Google Drive.', type: 'success' });
            } else {
                setStatusMsg({ text: `❌ ПОМИЛКА: ${data.detail || data.error || 'Не вдалося зберегти'}`, type: 'error' });
            }
        } catch (err) {
            setStatusMsg({ text: '❌ Сервер недоступний або стався таймаут. Перевірте інтернет.', type: 'error' });
        }
    };

    // 🔥 ОПТИМІЗАЦІЯ: useMemo для фільтрації, щоб інтерфейс не лагав при введенні тексту
    const filteredWorkers = useMemo(() => {
        const safeWorkers = Array.isArray(localWorkers) ? localWorkers : [];
        return safeWorkers.filter(w => {
            if (!w) return false;

            // 1. Пошук по імені
            const name = (w.full_name || '').toLowerCase();
            const searchMatches = name.includes(searchQuery.toLowerCase());

            // 2. Фільтр по професії
            const spec = getWorkerSpec(w);
            const filterMatches = activeFilters[spec] !== false;

            // 3. Фільтр Присутні/Відсутні
            const att = attendance[w.id] || { isPresent: false, hours: 0 };
            let attMatches = true;
            if (attFilter === 'PRESENT' && !att.isPresent) attMatches = false;
            if (attFilter === 'ABSENT' && att.isPresent) attMatches = false;

            return searchMatches && filterMatches && attMatches;
        });
    }, [localWorkers, searchQuery, activeFilters, attendance, attFilter]);

    const toggleFilter = (spec: string) => {
        setActiveFilters(prev => ({ ...prev, [spec]: !prev[spec] }));
    };

    return (
        <div className="screen fade-in-up" style={{ maxWidth: '1000px', width: '100%', padding: '20px', position: 'relative' }}>

            {/* 🔥 МОДАЛКА: ПІДТВЕРДЖЕННЯ АБО ПЕРЕЗАПИС */}
            {modalConfig.show && (
                <div style={{
                    position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
                    backgroundColor: 'rgba(0, 0, 0, 0.85)', backdropFilter: 'blur(8px)',
                    display: 'flex', justifyContent: 'center', alignItems: 'center', zIndex: 1000,
                    padding: '20px'
                }}>
                    <div className="fade-in-up" style={{
                        background: '#18181b', padding: '30px', borderRadius: '24px',
                        border: `2px solid ${modalConfig.type === 'overwrite' ? '#f59e0b' : '#3b82f6'}`, maxWidth: '450px', width: '100%', textAlign: 'center',
                        boxShadow: `0 20px 50px ${modalConfig.type === 'overwrite' ? 'rgba(245, 158, 11, 0.2)' : 'rgba(59, 130, 246, 0.2)'}`
                    }}>
                        <div style={{ fontSize: '4rem', marginBottom: '15px' }}>
                            {modalConfig.type === 'overwrite' ? '⚠️' : '❓'}
                        </div>
                        <h2 style={{ color: modalConfig.type === 'overwrite' ? '#f59e0b' : '#3b82f6', fontSize: '2rem', marginBottom: '15px', textTransform: 'uppercase' }}>
                            {modalConfig.type === 'overwrite' ? 'Увага!' : 'Підтвердження'}
                        </h2>
                        <p style={{ color: '#a1a1aa', fontSize: '1.2rem', lineHeight: '1.5', marginBottom: '30px' }}>
                            {modalConfig.type === 'overwrite'
                                ? <><b style={{color: '#fff'}}>Звіт за сьогодні ВЖЕ БУВ ВІДПРАВЛЕНИЙ.</b><br/><br/>Бажаєте перезаписати базу та створити Звіт №2 на Google Drive?</>
                                : 'Ви впевнені, що хочете закрити зміну та відправити звіт керівництву?'}
                        </p>

                        <button
                            onClick={executeCloseShift}
                            style={{
                                width: '100%', padding: '16px', borderRadius: '12px', border: 'none',
                                background: modalConfig.type === 'overwrite' ? 'linear-gradient(135deg, #f59e0b 0%, #d97706 100%)' : 'linear-gradient(135deg, #3b82f6 0%, #2563eb 100%)',
                                color: '#fff', fontSize: '1.2rem', fontWeight: 'bold', marginBottom: '15px', cursor: 'pointer'
                            }}
                        >
                            {modalConfig.type === 'overwrite' ? 'Так, перезаписати звіт' : 'Так, відправити звіт'}
                        </button>
                        <button
                            onClick={() => setModalConfig({ show: false, type: 'initial' })}
                            style={{
                                width: '100%', padding: '16px', borderRadius: '12px', border: '1px solid #3f3f46',
                                background: '#27272a', color: '#fff', fontSize: '1.2rem', fontWeight: 'bold', cursor: 'pointer'
                            }}
                        >
                            Ні, скасувати
                        </button>
                    </div>
                </div>
            )}

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%', marginBottom: '30px' }}>
                <h1 className="screen-title" style={{ fontSize: '2.5rem', margin: 0 }}>Панель бригадира</h1>
                <button
                    className="btn-primary"
                    style={{
                        margin: 0, padding: '15px 30px', width: 'auto', fontSize: '1.4rem',
                        background: shiftStatus === 'closed' ? 'linear-gradient(135deg, #f59e0b 0%, #d97706 100%)' : ''
                    }}
                    onClick={handleSaveClick}
                >
                    {shiftStatus === 'closed' ? '🔄 ПЕРЕЗАПИСАТИ ЗМІНУ' : '💾 ЗБЕРЕГТИ ЗМІНУ'}
                </button>
            </div>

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

            {foremanStep === 'ATTENDANCE' && (
                <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '10px' }}>

                    {/* 🔥 ФІЛЬТРИ ПРИСУТНОСТІ */}
                    <div style={{ display: 'flex', gap: '10px', marginBottom: '10px' }}>
                        <button onClick={() => setAttFilter('ALL')} style={{ padding: '8px 16px', borderRadius: '12px', border: 'none', fontWeight: 'bold', color: '#fff', cursor: 'pointer', background: attFilter === 'ALL' ? '#3b82f6' : '#27272a' }}>Всі</button>
                        <button onClick={() => setAttFilter('PRESENT')} style={{ padding: '8px 16px', borderRadius: '12px', border: 'none', fontWeight: 'bold', color: '#fff', cursor: 'pointer', background: attFilter === 'PRESENT' ? '#10b981' : '#27272a' }}>Присутні</button>
                        <button onClick={() => setAttFilter('ABSENT')} style={{ padding: '8px 16px', borderRadius: '12px', border: 'none', fontWeight: 'bold', color: '#fff', cursor: 'pointer', background: attFilter === 'ABSENT' ? '#f97316' : '#27272a' }}>Відсутні</button>
                    </div>

                    <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', marginBottom: '5px' }}>
                        {Object.keys(activeFilters || {}).map(spec => (
                            <button
                                key={spec}
                                onClick={() => toggleFilter(spec)}
                                style={{
                                    padding: '8px 16px',
                                    borderRadius: '20px',
                                    background: activeFilters[spec] ? '#10b981' : '#27272a',
                                    color: activeFilters[spec] ? '#fff' : '#71717a',
                                    border: 'none',
                                    cursor: 'pointer',
                                    fontSize: '1rem',
                                    fontWeight: 'bold',
                                    transition: 'all 0.2s',
                                    display: 'flex',
                                    alignItems: 'center',
                                    gap: '6px'
                                }}
                            >
                                {spec} {activeFilters[spec] ? '✓' : '×'}
                            </button>
                        ))}
                    </div>

                    <input
                        type="text"
                        className="kiosk-input search-input"
                        placeholder="🔍 Пошук працівника..."
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        style={{ width: '100%', maxWidth: '100%', marginBottom: '15px', fontSize: '1.5rem', textAlign: 'left', paddingLeft: '20px' }}
                    />

                    <div style={{ maxHeight: '45vh', overflowY: 'auto', paddingRight: '10px' }}>
                        {filteredWorkers.map(w => {
                            if (!w || !w.id) return null;
                            const att = attendance[w.id] || { isPresent: false, hours: 0 };
                            const specLabel = getWorkerSpec(w);

                            return (
                                <div key={w.id} style={{
                                    display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                                    background: '#18181b', padding: '15px 20px', borderRadius: '15px',
                                    marginBottom: '10px', border: `1px solid ${att.isPresent ? '#f97316' : '#3f3f46'}`,
                                    transition: 'all 0.2s'
                                }}>

                                    <div style={{ flex: 1 }}>
                                        <span style={{ fontSize: '1.5rem', fontWeight: 'bold', color: att.isPresent ? '#fff' : '#71717a' }}>
                                            {w.full_name || 'Невідомо'}
                                        </span>
                                        <span style={{ fontSize: '1.1rem', color: att.isPresent ? '#eab308' : '#52525b', marginLeft: '10px', fontWeight: 'bold' }}>
                                            ({specLabel})
                                        </span>
                                    </div>

                                    <div style={{ display: 'flex', alignItems: 'center', gap: '15px' }}>
                                        {att.isPresent && (
                                            <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                                <span style={{ color: '#a1a1aa', fontSize: '1.2rem', textTransform: 'uppercase' }}>Годин:</span>
                                                <input
                                                    type="number"
                                                    min="1"
                                                    className="kiosk-input"
                                                    value={att.hours}
                                                    onChange={(e) => handleHoursChange(w.id, e.target.value)}
                                                    onBlur={() => handleHoursBlur(w.id)}
                                                    style={{ width: '80px', height: '50px', fontSize: '2rem', padding: '5px', textAlign: 'center' }}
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
                            <div style={{ textAlign: 'center', color: '#71717a', fontSize: '1.5rem', padding: '40px' }}>
                                Працівників не знайдено.
                            </div>
                        )}
                    </div>
                </div>
            )}

            {foremanStep === 'WORK_LOGS' && (
                <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '20px' }}>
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
                                    {(Array.isArray(localOrders) ? localOrders : []).map(o => <option key={o.id} value={o.id}>{o.order_number}</option>)}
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
                                <input
                                    className="kiosk-input"
                                    type="number"
                                    min="1"
                                    style={{ width: '100%', maxWidth: '100%', fontSize: '1.5rem', padding: '15px' }}
                                    value={taskAmount}
                                    onChange={e => {
                                        const val = e.target.value;
                                        if (val === '' || val === '0') setTaskAmount('');
                                        else setTaskAmount(val.replace(/\D/g, ''));
                                    }}
                                    onBlur={() => {
                                        if (!taskAmount || parseInt(taskAmount) < 1) setTaskAmount('1');
                                    }}
                                />
                            </div>
                            <button className="btn-primary" style={{ margin: 0, padding: '15px 30px', height: '62px', maxWidth: '100%' }} onClick={addWorkLog}>
                                + ДОДАТИ
                            </button>
                        </div>
                    </div>

                    <div style={{ maxHeight: '30vh', overflowY: 'auto', paddingRight: '10px' }}>
                        {workLogs.map((log, idx) => {
                            const workerName = safeWorkers.find(w => w.id === log.worker_id)?.full_name || 'Невідомо';
                            const orderNum = (Array.isArray(localOrders) ? localOrders : []).find(o => o.id === log.order_id)?.order_number || 'Невідомо';
                            return (
                                <div key={idx} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '15px 20px', background: '#09090b', borderRadius: '15px', border: '1px dashed #f97316', marginBottom: '10px' }}>
                                    <div>
                                        <div style={{ fontSize: '1.4rem', fontWeight: 'bold', color: '#fff' }}>
                                            {workerName} <span style={{ color: '#eab308' }}>— {log.amount} шт. ({log.task_type})</span>
                                        </div>
                                        <div style={{ fontSize: '1.1rem', color: '#a1a1aa', marginTop: '5px' }}>Замовлення: {orderNum}</div>
                                    </div>
                                    <button onClick={() => removeWorkLog(log.id, idx)} style={{ background: 'transparent', border: 'none', color: '#ef4444', fontSize: '2.5rem', cursor: 'pointer', padding: '0 10px' }}>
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

            <button className="btn-secondary" style={{ marginTop: '30px', width: '100%', maxWidth: '100%' }} onClick={onLogout}>
                ← Вийти з панелі бригадира
            </button>
        </div>
    );
}