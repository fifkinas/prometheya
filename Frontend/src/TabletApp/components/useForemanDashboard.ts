import { useState, useEffect, useMemo, useCallback } from 'react';
import { usePersistentState } from '@/hooks/usePersistentState';
import type { WorkerInfo, OrderInfo, WorkLogItem, TaskType } from '@/types';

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

export const getShortSpecName = (spec: string): string => {
    const words = spec.split(' ');
    if (words.length === 2) {
        const secondWord = words[1].charAt(0).toUpperCase() + words[1].slice(1);
        return `${words[0][0].toUpperCase()}. ${secondWord}`;
    } else if (words.length > 2) {
        return words.map(w => w[0].toUpperCase()).join('');
    }
    return spec;
};

export function useForemanDashboard({ workersList, activeOrders, foremanCode }: any) {
    const [currentShiftId, setCurrentShiftId] = useState<number | null>(null);
    const [shiftStatus, setShiftStatus] = useState<'draft' | 'closed'>('draft');

    // 🔥 ДОДАНО: Стан тепер зберігає і години, і хвилини
    const [attendance, setAttendance] = useState<Record<number, { isPresent: boolean, hours: number | string, minutes: number }>>({});

    const [workLogs, setWorkLogs] = useState<(WorkLogItem & { id?: number })[]>([]);
    const [localWorkers, setLocalWorkers] = useState<WorkerInfo[]>(Array.isArray(workersList) ? workersList : []);
    const [localOrders, setLocalOrders] = useState<OrderInfo[]>(Array.isArray(activeOrders) ? activeOrders : []);
    const [attendanceFetched, setAttendanceFetched] = useState(false);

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

    const [infoModalWorker, setInfoModalWorker] = useState<WorkerInfo | null>(null);
    const [deleteConfirmWorkerId, setDeleteConfirmWorkerId] = useState<number | null>(null);

    const safeWorkers = useMemo(() => {
        const arr = Array.isArray(localWorkers) ? localWorkers : [];
        return arr.filter(w => {
            if (!w) return false;
            return getWorkerSpec(w) !== 'Директор' && w.system_role !== 'super_admin';
        });
    }, [localWorkers]);

    const safeOrders = useMemo(() => Array.isArray(localOrders) ? localOrders : [], [localOrders]);

    useEffect(() => {
        if (statusMsg.text && statusMsg.type === 'success') {
            const timer = setTimeout(() => setStatusMsg({ text: '', type: '' }), 3000);
            return () => clearTimeout(timer);
        }
    }, [statusMsg]);

    useEffect(() => {
        if (!foremanCode) return;

        fetch('/api/v1/foreman/workers', { headers: { 'admin-code': foremanCode }, credentials: 'include' })
            .then(res => res.ok ? res.json() : [])
            .then(data => setLocalWorkers(Array.isArray(data) ? data : []))
            .catch(() => setLocalWorkers([]));

        fetch('/api/v1/foreman/orders/active', { headers: { 'admin-code': foremanCode }, credentials: 'include' })
            .then(res => res.ok ? res.json() : [])
            .then(data => setLocalOrders(Array.isArray(data) ? data : []))
            .catch(() => setLocalOrders([]));

        fetch(`/api/v1/foreman/shift/current?t=${Date.now()}`, { headers: { 'admin-code': foremanCode }, credentials: 'include' })
            .then(async res => {
                if (!res.ok) throw await res.json().catch(() => ({}));
                return res.json();
            })
            .then((data: any) => {
                if (data && data.status === 'success') {
                    setCurrentShiftId(data.shift_id);
                    setShiftStatus(data.shift_status || 'draft');
                    // 🔥 ДОДАНО: Читаємо хвилини з бекенду
                    const cloudAtt: Record<number, { isPresent: boolean, hours: number | string, minutes: number }> = {};
                    if (Array.isArray(data.attendances)) {
                        data.attendances.forEach((a: any) => { cloudAtt[a.worker_id] = { isPresent: a.is_present, hours: a.hours, minutes: a.minutes || 0 }; });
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
    }, [foremanCode]);

    useEffect(() => {
        if (safeWorkers.length > 0 && attendanceFetched) {
            if (safeWorkers[0]?.id && !selectedWorker) setSelectedWorker(String(safeWorkers[0].id));
            if (safeOrders[0]?.id && !selectedOrder) setSelectedOrder(String(safeOrders[0].id));
        }
    }, [safeWorkers, safeOrders, attendanceFetched]);

    const toggleAttendance = useCallback((workerId: number) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 8, minutes: 0 };
            const newIsPresent = !current.isPresent;
            const newHours = newIsPresent ? 8 : 1;
            const newMinutes = newIsPresent ? 0 : 0;
            if (currentShiftId && foremanCode) {
                fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${workerId}`, {
                    method: 'PUT', headers: { 'Content-Type': 'application/json', 'admin-code': foremanCode }, credentials: 'include',
                    body: JSON.stringify({ is_present: newIsPresent, hours: newHours, minutes: newMinutes })
                }).catch(e => console.error("Помилка", e));
            }
            return { ...prev, [workerId]: { isPresent: newIsPresent, hours: newHours, minutes: newMinutes } };
        });
    }, [currentShiftId, foremanCode]);

    const handleHoursChange = useCallback((workerId: number, value: string) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 8, minutes: 0 };
            let newHours: number | string = '';
            if (value !== '') newHours = Math.min(parseInt(value.replace(/\D/g, ''), 10) || 0, 24);
            return { ...prev, [workerId]: { ...current, hours: newHours } };
        });
    }, []);

    const handleHoursBlur = useCallback((workerId: number) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 8, minutes: 0 };
            let finalHours = current.hours;
            if (finalHours === '' || finalHours === 0 || finalHours === '0') finalHours = 1;

            if (currentShiftId && current.isPresent && foremanCode) {
                fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${workerId}`, {
                    method: 'PUT', headers: { 'Content-Type': 'application/json', 'admin-code': foremanCode }, credentials: 'include',
                    body: JSON.stringify({ is_present: true, hours: finalHours, minutes: current.minutes })
                }).catch(e => console.error("Помилка", e));
            }
            return { ...prev, [workerId]: { ...current, hours: finalHours } };
        });
    }, [currentShiftId, foremanCode]);

    // 🔥 НОВА ФУНКЦІЯ: Зміна хвилин
    const handleMinutesChange = useCallback((workerId: number, value: number) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 8, minutes: 0 };
            if (currentShiftId && current.isPresent && foremanCode) {
                fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${workerId}`, {
                    method: 'PUT', headers: { 'Content-Type': 'application/json', 'admin-code': foremanCode }, credentials: 'include',
                    body: JSON.stringify({ is_present: true, hours: current.hours === '' ? 0 : current.hours, minutes: value })
                }).catch(e => console.error("Помилка", e));
            }
            return { ...prev, [workerId]: { ...current, minutes: value } };
        });
    }, [currentShiftId, foremanCode]);

    const addWorkLog = useCallback(async () => {
        if (!selectedWorker || !selectedOrder || !taskAmount || !currentShiftId || !foremanCode) return;
        const newLogPayload = { worker_id: parseInt(selectedWorker), order_id: parseInt(selectedOrder), task_type: taskType, amount: parseInt(taskAmount) };
        try {
            const res = await fetch(`/api/v1/foreman/shift/${currentShiftId}/log`, {
                method: 'POST', headers: { 'Content-Type': 'application/json', 'admin-code': foremanCode }, credentials: 'include', body: JSON.stringify(newLogPayload)
            });
            const data = await res.json();
            if (data.status === 'success') {
                setWorkLogs(prev => [{ ...newLogPayload, id: data.log_id }, ...prev]);
                setTaskAmount('1');
            } else setStatusMsg({ text: `❌ Помилка: ${data.detail}`, type: 'error' });
        } catch (e) { setStatusMsg({ text: '❌ Помилка', type: 'error' }); }
    }, [selectedWorker, selectedOrder, taskType, taskAmount, currentShiftId, foremanCode]);

    const removeWorkLog = useCallback((logId: number | undefined, indexToRemove: number) => {
        setWorkLogs(prev => prev.filter((_, index) => index !== indexToRemove));
        if (logId && foremanCode) {
            fetch(`/api/v1/foreman/shift/log/${logId}`, { method: 'DELETE', headers: { 'admin-code': foremanCode }, credentials: 'include' }).catch(e => console.error(e));
        }
    }, [foremanCode]);

    const executeCloseShift = useCallback(async () => {
        if (!currentShiftId || !foremanCode) return;
        setModalConfig({ show: false, type: 'initial' });
        setStatusMsg({ text: '⏳ Зберігаємо...', type: 'warning' });
        try {
            const res = await fetch(`/api/v1/foreman/shift/${currentShiftId}/close`, { method: 'POST', headers: { 'admin-code': foremanCode }, credentials: 'include' });
            const data = await res.json().catch(() => ({}));
            if (res.ok && data.status === 'success') {
                setShiftStatus('closed');
                setTaskAmount('1');
                setSearchQuery('');
                setStatusMsg({ text: '✅ Звіт збережено!', type: 'success' });
            } else setStatusMsg({ text: `❌ ПОМИЛКА: ${data.detail}`, type: 'error' });
        } catch (err) { setStatusMsg({ text: '❌ Помилка сервера.', type: 'error' }); }
    }, [currentShiftId, foremanCode, setSearchQuery, setTaskAmount]);

    const deleteWorker = async (workerId: number, confirmed: boolean = false) => {
        if (!confirmed) return;
        try {
            const res = await fetch(`/api/v1/admin/worker/${workerId}`, { method: 'DELETE', headers: { 'admin-code': foremanCode } });
            if (res.ok) {
                setLocalWorkers(prev => prev.filter(w => w.id !== workerId));
                setInfoModalWorker(null);
                setDeleteConfirmWorkerId(null);
                setStatusMsg({ text: '✅ Працівника успішно видалено', type: 'success' });
            } else {
                const data = await res.json();
                setInfoModalWorker(null);
                setDeleteConfirmWorkerId(null);
                setStatusMsg({ text: `❌ Помилка: ${data.detail}`, type: 'error' });
            }
        } catch (e) {
            setInfoModalWorker(null);
            setDeleteConfirmWorkerId(null);
            setStatusMsg({ text: '❌ Помилка з\'єднання', type: 'error' });
        }
    };

    const availableSpecs = useMemo(() => {
        const specs = new Set<string>();
        safeWorkers.forEach(w => {
            if (w) specs.add(getWorkerSpec(w));
        });
        const desiredOrder = Object.values(ROLE_TRANSLATIONS);
        return Array.from(specs).sort((a, b) => {
            const indexA = desiredOrder.indexOf(a);
            const indexB = desiredOrder.indexOf(b);
            const posA = indexA !== -1 ? indexA : 999;
            const posB = indexB !== -1 ? indexB : 999;
            return posA - posB;
        });
    }, [safeWorkers]);

    const filteredWorkers = useMemo(() => {
        return safeWorkers.filter((w: WorkerInfo) => {
            if (!w) return false;
            const searchMatches = (w.full_name || '').toLowerCase().includes(searchQuery.toLowerCase());
            const spec = getWorkerSpec(w);
            const filterMatches = activeFilters[spec] !== false;

            const att = attendance[w.id] || { isPresent: true, hours: 8, minutes: 0 };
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
            safeWorkers, safeOrders, currentShiftId, infoModalWorker, deleteConfirmWorkerId
        },
        actions: {
            setModalConfig, setForemanStep, setSearchQuery, setShowPresent, setShowAbsent,
            setActiveFilters, setSelectedWorker, setSelectedOrder, setTaskType, setTaskAmount,
            toggleAttendance, handleHoursChange, handleHoursBlur, handleMinutesChange, addWorkLog, removeWorkLog, executeCloseShift,
            setInfoModalWorker, deleteWorker, setDeleteConfirmWorkerId,
            toggleFilter: useCallback((spec: string) => setActiveFilters((prev: Record<string, boolean>) => {
                const isCurrentlyActive = prev[spec] !== false;
                return { ...prev, [spec]: !isCurrentlyActive };
            }), [setActiveFilters])
        },
        computed: { filteredWorkers, availableSpecs }
    };
}