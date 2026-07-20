import { useState, useEffect, useMemo, useCallback } from 'react';
import { usePersistentState } from '@/hooks/usePersistentState';
import type { WorkerInfo, OrderInfo, WorkLogItem, TaskType } from '@/types';

// 🔥 ПОВНИЙ СЛОВНИК ТВОЇХ СПЕЦІАЛІЗАЦІЙ
export const ROLE_TRANSLATIONS: Record<string, string> = {
    'solderer': 'Пайщик',
    'welder': 'Сварщик',
    'handyman': 'Різноробочий',
    'packer': 'Упаковщик',
    'preparator': 'Препаратор',
    'feeder': 'Фідер',
    'assembler': 'Оператор позиції комплектування',
    'trainee': 'Стажер',
    'student': 'Студент',

    'senior_solderer': 'Старший пайщик',
    'senior_welder': 'Старший сварщик',
    'group_leader': 'Груп лідер',
    'industrial_engineer': 'Індастріал інженер',
    'product_engineer': 'Продукт інженер',
    'shift_supervisor': 'Керівник зміни',
    'director': 'Директор',
};

export const getWorkerSpec = (w: any): string => {
    if (!w) return 'Інше';
    const spec = w.specialization;
    if (spec && ROLE_TRANSLATIONS[spec]) {
        return ROLE_TRANSLATIONS[spec];
    }
    return 'Різноробочий';
};

export function useForemanDashboard({ workersList, activeOrders }: any) {
    // ==========================================
    // 1. ДАННІ З СЕРВЕРА (Оновлюються лише хуком)
    // ==========================================
    const [currentShiftId, setCurrentShiftId] = useState<number | null>(null);
    const [shiftStatus, setShiftStatus] = useState<'draft' | 'closed'>('draft');
    const [attendance, setAttendance] = useState<Record<number, { isPresent: boolean, hours: number | string }>>({});
    const [workLogs, setWorkLogs] = useState<(WorkLogItem & { id?: number })[]>([]);

    const [localWorkers, setLocalWorkers] = useState<WorkerInfo[]>(Array.isArray(workersList) ? workersList : []);
    const [localOrders, setLocalOrders] = useState<OrderInfo[]>(Array.isArray(activeOrders) ? activeOrders : []);
    const [attendanceFetched, setAttendanceFetched] = useState(false);

    // ==========================================
    // 2. СТАН UI ТА ФІЛЬТРИ (Зберігаються в LocalStorage)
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

    const safeWorkers = useMemo(() => Array.isArray(localWorkers) ? localWorkers : [], [localWorkers]);
    const safeOrders = useMemo(() => Array.isArray(localOrders) ? localOrders : [], [localOrders]);

    // 🔥 Автоматичне очищення повідомлення про успіх через 3 сек
    useEffect(() => {
        if (statusMsg.text && statusMsg.type === 'success') {
            const timer = setTimeout(() => setStatusMsg({ text: '', type: '' }), 3000);
            return () => clearTimeout(timer);
        }
    }, [statusMsg]);

    // --- ЗАВАНТАЖЕННЯ ДАНИХ (Workers, Orders, Shift) ---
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

    useEffect(() => {
        fetch(`/api/v1/foreman/shift/current?t=${Date.now()}`, { credentials: 'include' })
            .then(async res => {
                if (!res.ok) throw await res.json().catch(() => ({}));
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
                setStatusMsg({ text: `❌ Помилка: ${e.detail || e.message || 'Збій авторизації'}`, type: 'error' });
                setAttendanceFetched(true);
            });
    }, []);

    // Авто-вибір селектів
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
    // ФУНКЦІЇ УПРАВЛІННЯ (Оптимізовані через useCallback)
    // ==========================================

    const toggleAttendance = useCallback((workerId: number) => {
        setAttendance(prev => {
            const isCurrentlyPresent = prev[workerId]?.isPresent ?? true;
            const newIsPresent = !isCurrentlyPresent;
            const newHours = newIsPresent ? 8 : 1;

            // Фонові запити (Optimistic Update)
            if (currentShiftId) {
                fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${workerId}`, {
                    method: 'PUT', headers: { 'Content-Type': 'application/json' }, credentials: 'include',
                    body: JSON.stringify({ is_present: newIsPresent, hours: newHours })
                }).catch(e => console.error("Помилка синхронізації явки", e));
            }

            return { ...prev, [workerId]: { isPresent: newIsPresent, hours: newHours } };
        });
        // 🔥 МИ НЕ ЗМІНЮЄМО shiftStatus. Кнопка не буде скидатися на "Зберегти".
    }, [currentShiftId]);

    const handleHoursChange = useCallback((workerId: number, value: string) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 8 };
            let newHours: number | string = '';
            if (value !== '') {
                newHours = Math.min(parseInt(value.replace(/\D/g, ''), 10) || 0, 24);
            }
            return { ...prev, [workerId]: { isPresent: current.isPresent, hours: newHours } };
        });
    }, []);

    const handleHoursBlur = useCallback((workerId: number) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 8 };
            let finalHours = current.hours;

            if (finalHours === '' || finalHours === 0 || finalHours === '0') finalHours = 1;

            if (currentShiftId && current.isPresent) {
                fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${workerId}`, {
                    method: 'PUT', headers: { 'Content-Type': 'application/json' }, credentials: 'include',
                    body: JSON.stringify({ is_present: true, hours: finalHours })
                }).catch(e => console.error("Помилка синхронізації годин", e));
            }

            return { ...prev, [workerId]: { isPresent: current.isPresent, hours: finalHours } };
        });
    }, [currentShiftId]);

    const addWorkLog = useCallback(async () => {
        if (!selectedWorker || !selectedOrder || !taskAmount || !currentShiftId) {
            setStatusMsg({ text: '❌ Відсутні дані або ID зміни.', type: 'error' });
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
    }, [selectedWorker, selectedOrder, taskType, taskAmount, currentShiftId]);

    const removeWorkLog = useCallback((logId: number | undefined, indexToRemove: number) => {
        setWorkLogs(prev => prev.filter((_, index) => index !== indexToRemove));
        if (logId) {
            fetch(`/api/v1/foreman/shift/log/${logId}`, { method: 'DELETE', credentials: 'include' })
                .catch(e => console.error("Помилка видалення", e));
        }
    }, []);

    const executeCloseShift = useCallback(async () => {
        if (!currentShiftId) {
            setStatusMsg({ text: '❌ Відсутній ID зміни.', type: 'error' });
            setModalConfig({ show: false, type: 'initial' });
            return;
        }

        setModalConfig({ show: false, type: 'initial' });
        setStatusMsg({ text: '⏳ Зберігаємо в Базу та вивантажуємо на Google Drive...', type: 'warning' });

        try {
            const res = await fetch(`/api/v1/foreman/shift/${currentShiftId}/close`, { method: 'POST', credentials: 'include' });
            const data = await res.json().catch(() => ({}));

            if (res.ok && data.status === 'success') {
                setShiftStatus('closed'); // Фіксуємо статус після успішного збереження
                setTaskAmount('1');
                setSearchQuery('');
                setStatusMsg({ text: '✅ УСПІШНО! Звіт збережено в БД та на Google Drive.', type: 'success' });
            } else {
                setStatusMsg({ text: `❌ ПОМИЛКА: ${data.detail || data.error || 'Не вдалося зберегти'}`, type: 'error' });
            }
        } catch (err) {
            setStatusMsg({ text: '❌ Сервер недоступний або стався таймаут.', type: 'error' });
        }
    }, [currentShiftId, setSearchQuery, setTaskAmount]);

    // --- МЕМОІЗОВАНА ФІЛЬТРАЦІЯ (Щоб не лагав інтерфейс під час вводу) ---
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
            toggleFilter: useCallback((spec: string) => setActiveFilters((prev: Record<string, boolean>) => ({ ...prev, [spec]: !prev[spec] })), [setActiveFilters])
        },
        computed: { filteredWorkers }
    };
}