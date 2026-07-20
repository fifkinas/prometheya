import { useState, useEffect, useMemo } from 'react';
import { usePersistentState } from '@/hooks/usePersistentState';
import type { WorkerInfo, OrderInfo, WorkLogItem, TaskType } from '@/types';

// 🔥 ПОВНИЙ СЛОВНИК ТВОЇХ СПЕЦІАЛІЗАЦІЙ
export const ROLE_TRANSLATIONS: Record<string, string> = {
    'solderer': 'Пайщик',
    'welder': 'Сварщик',
    'packer': 'Упаковщик',
    'preparator': 'Препаратор',
    'feeder': 'Фідер',
    'assembler': 'Оператор позиції комплектування',
    'student': 'Студент',
    'trainee': 'Стажер',
    'senior_welder': 'Старший сварщик',
    'shift_supervisor': 'Керівник зміни',
    'product_engineer': 'Продукт інженер',
    'director': 'Директор',
    'industrial_engineer': 'Індастріал інженер',
    'group_leader': 'Груп лідер',
    'senior_solderer': 'Старший пайщик'
};

export const getWorkerSpec = (w: any): string => {
    if (!w) return 'Інше';
    const spec = w.specialization;
    // Якщо спеціалізація є в нашому словнику - повертаємо українську/російську назву
    if (spec && ROLE_TRANSLATIONS[spec]) {
        return ROLE_TRANSLATIONS[spec];
    }
    // Дефолтна назва
    return 'Різноробочий';
};

export function useForemanDashboard({ workersList, activeOrders }: any) {
    // ==========================================
    // 1. ДАННЫЕ С СЕРВЕРА (НЕ КЭШИРУЕМ!)
    // ==========================================
    const [currentShiftId, setCurrentShiftId] = useState<number | null>(null);
    const [shiftStatus, setShiftStatus] = useState<'draft' | 'closed'>('draft');
    const [attendance, setAttendance] = useState<Record<number, { isPresent: boolean, hours: number | string }>>({});
    const [workLogs, setWorkLogs] = useState<(WorkLogItem & { id?: number })[]>([]);

    const [localWorkers, setLocalWorkers] = useState<WorkerInfo[]>(Array.isArray(workersList) ? workersList : []);
    const [localOrders, setLocalOrders] = useState<OrderInfo[]>(Array.isArray(activeOrders) ? activeOrders : []);
    const [attendanceFetched, setAttendanceFetched] = useState(false);

    // ==========================================
    // 2. ПОЛЬЗОВАТЕЛЬСКИЙ ВВОД (КЭШИРУЕМ!)
    // ==========================================
    const [foremanStep, setForemanStep] = usePersistentState<'ATTENDANCE' | 'WORK_LOGS'>('foreman_step', 'ATTENDANCE');
    const [searchQuery, setSearchQuery] = usePersistentState<string>('foreman_search', '');
    const [showPresent, setShowPresent] = usePersistentState<boolean>('foreman_show_present', true);
    const [showAbsent, setShowAbsent] = usePersistentState<boolean>('foreman_show_absent', true);
    const [activeFilters, setActiveFilters] = usePersistentState<Record<string, boolean>>('foreman_filters', {});

    const [selectedWorker, setSelectedWorker] = usePersistentState<string>('foreman_selected_worker', '');
    const [selectedOrder, setSelectedOrder] = usePersistentState<string>('foreman_selected_order', '');
    const [taskType, setTaskType] = usePersistentState<TaskType>('foreman_task_type', 'Пайка');
    const [taskAmount, setTaskAmount] = usePersistentState<string>('foreman_task_amount', '1');

    const [modalConfig, setModalConfig] = useState<{ show: boolean, type: 'initial' | 'overwrite' }>({ show: false, type: 'initial' });
    const [statusMsg, setStatusMsg] = useState<{ text: string; type: 'success' | 'error' | 'warning' | '' }>({ text: '', type: '' });

    const safeWorkers = Array.isArray(localWorkers) ? localWorkers : [];
    const safeOrders = Array.isArray(localOrders) ? localOrders : [];

    // 🔥 АВТОМАТИЧНЕ ЗНИКНЕННЯ ПЛАШКИ УСПІХУ ЧЕРЕЗ 3 СЕКУНДИ
    useEffect(() => {
        if (statusMsg.text && statusMsg.type === 'success') {
            const timer = setTimeout(() => {
                setStatusMsg({ text: '', type: '' });
            }, 3000);
            return () => clearTimeout(timer);
        }
    }, [statusMsg]);

    // --- ЗАГРУЗКА РАБОЧИХ И ЗАКАЗОВ ---
    useEffect(() => {
        if (!Array.isArray(workersList) || workersList.length === 0) {
            fetch('/api/v1/foreman/workers', { credentials: 'include' })
                .then(res => res.ok ? res.json() : [])
                .then(data => setLocalWorkers(Array.isArray(data) ? data : []))
                .catch(() => setLocalWorkers([]));
        } else setLocalWorkers(workersList);

        if (!Array.isArray(activeOrders) || activeOrders.length === 0) {
            fetch('/api/v1/foreman/orders/active', { credentials: 'include' })
                .then(res => res.ok ? res.json() : [])
                .then(data => setLocalOrders(Array.isArray(data) ? data : []))
                .catch(() => setLocalOrders([]));
        } else setLocalOrders(activeOrders);
    }, [workersList, activeOrders]);

    // --- ЗАГРУЗКА АКТИВНОЙ СМЕНЫ ИЗ БД ---
    useEffect(() => {
        fetch(`/api/v1/foreman/shift/current?t=${Date.now()}`, { credentials: 'include' })
            .then(async res => {
                if (!res.ok) {
                    const err = await res.json().catch(() => ({}));
                    setStatusMsg({ text: `❌ Помилка сервера: ${err.detail || res.status}. Можливо, злетіла авторизація. Натисніть "Вийти" та увійдіть знову.`, type: 'error' });
                    return null;
                }
                return res.json();
            })
            .then((data: any) => {
                if (data && data.status === 'success') {
                    setCurrentShiftId(data.shift_id);
                    setShiftStatus(data.shift_status || 'draft');

                    const cloudAtt: Record<number, { isPresent: boolean, hours: number | string }> = {};
                    if (Array.isArray(data.attendances)) {
                        data.attendances.forEach((a: any) => {
                            cloudAtt[a.worker_id] = { isPresent: a.is_present, hours: a.hours };
                        });
                    }
                    setAttendance(cloudAtt);
                    if (Array.isArray(data.work_logs)) setWorkLogs(data.work_logs);
                }
                setAttendanceFetched(true);
            })
            .catch(e => {
                setStatusMsg({ text: `❌ Помилка мережі: ${e.message}`, type: 'error' });
                setAttendanceFetched(true);
            });
    }, []);

    // Авто-выбор фильтров и селектов
    useEffect(() => {
        if (safeWorkers.length > 0 && attendanceFetched) {
            if (Object.keys(activeFilters).length === 0) {
                const initialFilters: Record<string, boolean> = {};
                safeWorkers.forEach(w => { if (w) initialFilters[getWorkerSpec(w)] = true; });
                setActiveFilters(initialFilters);
            }
            if (safeWorkers[0]?.id && !selectedWorker) setSelectedWorker(String(safeWorkers[0].id));
            if (safeOrders[0]?.id && !selectedOrder) setSelectedOrder(String(safeOrders[0].id));
        }
    }, [safeWorkers, safeOrders, attendanceFetched]);


    // ==========================================
    // ФУНКЦИИ УПРАВЛЕНИЯ
    // ==========================================

    const toggleAttendance = async (workerId: number) => {
        const isCurrentlyPresent = attendance[workerId]?.isPresent ?? true;
        const newIsPresent = !isCurrentlyPresent;
        const newHours = newIsPresent ? 8 : 1;

        setAttendance(prev => ({ ...prev, [workerId]: { isPresent: newIsPresent, hours: newHours } }));

        if (currentShiftId) {
            try {
                await fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${workerId}`, {
                    method: 'PUT', headers: { 'Content-Type': 'application/json' }, credentials: 'include',
                    body: JSON.stringify({ is_present: newIsPresent, hours: newHours })
                });
            } catch (e) { console.error("Помилка синхронізації явки", e); }
        }
    };

    const handleHoursChange = (workerId: number, value: string) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 8 };
            let newHours: number | string = '';

            if (value !== '') {
                newHours = Math.min(parseInt(value.replace(/\D/g, ''), 10) || 0, 24);
            }

            return { ...prev, [workerId]: { isPresent: current.isPresent, hours: newHours } };
        });
    };

    const handleHoursBlur = async (workerId: number) => {
        const current = attendance[workerId] || { isPresent: true, hours: 8 };
        let finalHours = current.hours;

        if (finalHours === '' || finalHours === 0 || finalHours === '0') {
            finalHours = 1;
            setAttendance(prev => ({ ...prev, [workerId]: { isPresent: current.isPresent, hours: 1 } }));
        }

        if (currentShiftId && current.isPresent) {
            try {
                await fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${workerId}`, {
                    method: 'PUT', headers: { 'Content-Type': 'application/json' }, credentials: 'include',
                    body: JSON.stringify({ is_present: true, hours: finalHours })
                });
            } catch (e) { console.error("Помилка синхронізації годин", e); }
        }
    };

    const addWorkLog = async () => {
        if (!selectedWorker || !selectedOrder || !taskAmount || !currentShiftId) {
            setStatusMsg({ text: '❌ Відсутні дані або ID зміни. Зачекайте завантаження.', type: 'error' });
            return;
        }

        const newLogPayload = {
            worker_id: parseInt(selectedWorker),
            order_id: parseInt(selectedOrder),
            task_type: taskType,
            amount: parseInt(taskAmount)
        };

        try {
            const res = await fetch(`/api/v1/foreman/shift/${currentShiftId}/log`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'include',
                body: JSON.stringify(newLogPayload)
            });
            const data = await res.json();

            if (data.status === 'success') {
                setWorkLogs(prev => [{ ...newLogPayload, id: data.log_id }, ...prev]);
                setTaskAmount('1');
            } else {
                setStatusMsg({ text: `❌ Помилка: ${data.detail || 'Невідома помилка'}`, type: 'error' });
            }
        } catch (e) {
            setStatusMsg({ text: '❌ Помилка збереження виробітку', type: 'error' });
        }
    };

    const removeWorkLog = async (logId: number | undefined, indexToRemove: number) => {
        setWorkLogs(prev => prev.filter((_, index) => index !== indexToRemove));
        if (logId) {
            try {
                await fetch(`/api/v1/foreman/shift/log/${logId}`, { method: 'DELETE', credentials: 'include' });
            } catch (e) { console.error("Помилка видалення", e); }
        }
    };

    const executeCloseShift = async () => {
        if (!currentShiftId) {
            setStatusMsg({ text: '❌ Відсутній ID зміни. Натисніть "Вийти з панелі" та увійдіть знову.', type: 'error' });
            setModalConfig({ show: false, type: 'initial' });
            return;
        }

        setModalConfig({ show: false, type: 'initial' });
        setStatusMsg({ text: '⏳ Зберігаємо в Базу та вивантажуємо на Google Drive...', type: 'warning' });

        try {
            const res = await fetch(`/api/v1/foreman/shift/${currentShiftId}/close`, { method: 'POST', credentials: 'include' });
            const data = await res.json().catch(() => ({}));

            if (res.ok && data.status === 'success') {
                setShiftStatus('closed');
                setTaskAmount('1');
                setSearchQuery('');
                setStatusMsg({ text: '✅ УСПІШНО! Звіт збережено в БД та на Google Drive.', type: 'success' });
            } else {
                const errorDetail = data.detail
                    ? (typeof data.detail === 'object' ? JSON.stringify(data.detail) : data.detail)
                    : (data.error || 'Не вдалося зберегти');

                setStatusMsg({ text: `❌ ПОМИЛКА: ${errorDetail}`, type: 'error' });
            }
        } catch (err) {
            setStatusMsg({ text: '❌ Сервер недоступний або стався таймаут.', type: 'error' });
        }
    };

    const filteredWorkers = useMemo(() => {
        return safeWorkers.filter((w: WorkerInfo) => {
            if (!w) return false;
            const searchMatches = (w.full_name || '').toLowerCase().includes(searchQuery.toLowerCase());
            const filterMatches = activeFilters[getWorkerSpec(w)] !== false;

            const att = attendance[w.id] || { isPresent: true, hours: 8 };
            let attMatches = false;
            if (att.isPresent && showPresent) attMatches = true;
            if (!att.isPresent && showAbsent) attMatches = true;

            return searchMatches && filterMatches && attMatches;
        });
    }, [safeWorkers, searchQuery, activeFilters, attendance, showPresent, showAbsent]);

    return {
        state: {
            shiftStatus, modalConfig, statusMsg, foremanStep, searchQuery, showPresent, showAbsent,
            activeFilters, selectedWorker, selectedOrder, taskType, taskAmount, workLogs, attendance,
            safeWorkers, safeOrders, currentShiftId
        },
        actions: {
            setModalConfig, setForemanStep, setSearchQuery, setShowPresent, setShowAbsent,
            setActiveFilters, setSelectedWorker, setSelectedOrder, setTaskType, setTaskAmount,
            toggleAttendance, handleHoursChange, handleHoursBlur, addWorkLog, removeWorkLog, executeCloseShift,
            toggleFilter: (spec: string) => setActiveFilters((prev: Record<string, boolean>) => ({ ...prev, [spec]: !prev[spec] }))
        },
        computed: { filteredWorkers }
    };
}