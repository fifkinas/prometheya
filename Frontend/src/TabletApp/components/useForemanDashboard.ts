import { useState, useEffect, useMemo, useCallback } from 'react';
import { usePersistentState } from '@/hooks/usePersistentState';
import type { WorkerInfo, WorkLogItem, TaskType } from '@/types';
import { get, set } from 'idb-keyval';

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
    'director': 'Директор'
};

export const getWorkerSpec = (w: any): string => {
    if (!w || !w.specialization) return 'Без посади'; // 🔥 ФИКС: Теперь пустые должности не пропадают!
    const spec = w.specialization;
    if (ROLE_TRANSLATIONS[spec]) return ROLE_TRANSLATIONS[spec];
    return 'Без посади';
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

export function useForemanDashboard({ workersList, foremanCode }: any) {
    const [currentShiftId, setCurrentShiftId] = useState<number | null>(null);
    const [shiftStatus, setShiftStatus] = useState<'draft' | 'closed' | 'exported'>('draft');

    const [attendance, setAttendance] = useState<Record<number, { isPresent: boolean, hours: number | string, minutes: number, absence_reason?: string | null }>>({});
    const [workLogs, setWorkLogs] = useState<(WorkLogItem & { id?: number })[]>([]);
    const [localWorkers, setLocalWorkers] = useState<WorkerInfo[]>(Array.isArray(workersList) ? workersList : []);
    const [attendanceFetched, setAttendanceFetched] = useState(false);

    const [foremanStep, setForemanStep] = usePersistentState<'ATTENDANCE' | 'WORK_LOGS'>('foreman_step', 'ATTENDANCE');
    const [searchQuery, setSearchQuery] = usePersistentState<string>('foreman_search', '');
    const [showPresent, setShowPresent] = usePersistentState<boolean>('foreman_show_present', true);
    const [showAbsent, setShowAbsent] = usePersistentState<boolean>('foreman_show_absent', true);
    const [activeFilters, setActiveFilters] = usePersistentState<Record<string, boolean>>('foreman_filters', {});

    const [selectedWorker, setSelectedWorker] = usePersistentState<string>('foreman_selected_worker', '');
    const [modalConfig, setModalConfig] = useState<{ show: boolean, type: 'initial' | 'overwrite' }>({ show: false, type: 'initial' });
    const [statusMsg, setStatusMsg] = useState<{ text: string; type: 'success' | 'error' | 'warning' | '' }>({ text: '', type: '' });

    const [infoModalWorker, setInfoModalWorker] = useState<WorkerInfo | null>(null);
    const [deleteConfirmWorkerId, setDeleteConfirmWorkerId] = useState<number | null>(null);

    const safeWorkers = useMemo(() => Array.isArray(localWorkers) ? localWorkers : [], [localWorkers]);

    const showStatus = useCallback((text: string, type: 'success' | 'error' | 'warning' | '') => {
        setStatusMsg({ text, type });
    }, []);

    useEffect(() => {
        if (statusMsg.text && statusMsg.type === 'success') {
            const timer = setTimeout(() => setStatusMsg({ text: '', type: '' }), 4000);
            return () => clearTimeout(timer);
        }
    }, [statusMsg]);

    useEffect(() => {
        if (!foremanCode) return;

        fetch('/api/v1/foreman/workers', { headers: { 'admin-code': foremanCode }, credentials: 'include' })
            .then(res => res.ok ? res.json() : [])
            .then(data => setLocalWorkers(Array.isArray(data) ? data : []))
            .catch(() => setLocalWorkers([]));

        fetch(`/api/v1/foreman/shift/current?t=${Date.now()}`, { headers: { 'admin-code': foremanCode }, credentials: 'include' })
            .then(async res => {
                if (!res.ok) throw await res.json().catch(() => ({}));
                return res.json();
            })
            .then((data: any) => {
                if (data && data.status === 'success') {
                    setCurrentShiftId(data.shift_id);
                    setShiftStatus(data.shift_status || 'draft');
                    const cloudAtt: Record<number, { isPresent: boolean, hours: number | string, minutes: number, absence_reason: string | null }> = {};
                    if (Array.isArray(data.attendances)) {
                        data.attendances.forEach((a: any) => {
                            cloudAtt[a.worker_id] = {
                                isPresent: a.is_present,
                                hours: a.hours,
                                minutes: a.minutes || 0,
                                absence_reason: a.absence_reason || null
                            };
                        });
                    }
                    setAttendance(cloudAtt);
                    if (Array.isArray(data.work_logs)) {
                        setWorkLogs(data.work_logs.map((l: any) => ({
                            ...l,
                            battery_name: l.battery_name || 'Невідомо',
                            time_period: l.time_period || 'MORNING',
                            is_defect: l.is_defect || false
                        })));
                    }
                }
                setAttendanceFetched(true);
            })
            .catch(e => {
                showStatus(`Помилка: ${e.detail || e.message || 'Збій мережі'}`, 'error');
                setAttendanceFetched(true);
            });
    }, [foremanCode, showStatus]);

    useEffect(() => {
        if (safeWorkers.length > 0 && attendanceFetched) {
            if (safeWorkers[0]?.id && !selectedWorker) setSelectedWorker(String(safeWorkers[0].id));
        }
    }, [safeWorkers, attendanceFetched]);

    const toggleAttendance = useCallback((workerId: number) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
            const newIsPresent = !current.isPresent;
            const newHours = newIsPresent ? 9 : 0;
            const newMinutes = 0;

            if (currentShiftId && foremanCode) {
                fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${workerId}`, {
                    method: 'PUT', headers: { 'Content-Type': 'application/json', 'admin-code': foremanCode }, credentials: 'include',
                    body: JSON.stringify({ is_present: newIsPresent, hours: newHours, minutes: newMinutes, absence_reason: null })
                }).catch(() => console.log("Помилка фонового збереження"));
            }
            return { ...prev, [workerId]: { isPresent: newIsPresent, hours: newHours, minutes: newMinutes, absence_reason: null } };
        });
    }, [currentShiftId, foremanCode]);

    const setAbsenceReasonLocally = useCallback((workerId: number, reason: string) => {
        setAttendance(prev => ({
            ...prev,
            [workerId]: { ...(prev[workerId] || {}), isPresent: false, hours: 0, minutes: 0, absence_reason: reason }
        }));
    }, []);

    const handleHoursChange = useCallback((workerId: number, value: string) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
            let newHours: number | string = '';
            if (value !== '') newHours = Math.min(parseInt(value.replace(/\D/g, ''), 10) || 0, 24);
            return { ...prev, [workerId]: { ...current, hours: newHours } };
        });
    }, []);

    const handleHoursBlur = useCallback((workerId: number) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
            let finalHours = current.hours === '' ? 0 : current.hours;

            if (currentShiftId && current.isPresent && foremanCode) {
                fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${workerId}`, {
                    method: 'PUT', headers: { 'Content-Type': 'application/json', 'admin-code': foremanCode }, credentials: 'include',
                    body: JSON.stringify({ is_present: true, hours: finalHours, minutes: current.minutes, absence_reason: null })
                }).catch(() => {});
            }
            return { ...prev, [workerId]: { ...current, hours: finalHours } };
        });
    }, [currentShiftId, foremanCode]);

    const handleMinutesChange = useCallback((workerId: number, value: number) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
            if (currentShiftId && current.isPresent && foremanCode) {
                fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${workerId}`, {
                    method: 'PUT', headers: { 'Content-Type': 'application/json', 'admin-code': foremanCode }, credentials: 'include',
                    body: JSON.stringify({ is_present: true, hours: current.hours === '' ? 0 : current.hours, minutes: value, absence_reason: null })
                }).catch(() => {});
            }
            return { ...prev, [workerId]: { ...current, minutes: value } };
        });
    }, [currentShiftId, foremanCode]);

    const handleAddLog = useCallback(async (workerId: number, batteryName: string, taskType: TaskType, amount: number, timePeriod: 'MORNING' | 'AFTERNOON' | 'EVENING', isDefect: boolean = false) => {
        if (!currentShiftId || !foremanCode) return;
        const newLogPayload = { worker_id: workerId, battery_name: batteryName, task_type: taskType, amount: amount, time_period: timePeriod, is_defect: isDefect };

        try {
            const res = await fetch(`/api/v1/foreman/shift/${currentShiftId}/log`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'admin-code': foremanCode },
                credentials: 'include',
                body: JSON.stringify(newLogPayload)
            });
            const data = await res.json();
            if (data.status === 'success') {
                setWorkLogs(prev => [{ ...newLogPayload, id: data.log_id }, ...prev]);
                showStatus(isDefect ? 'Брак записано' : 'Успішно додано', isDefect ? 'error' : 'success');
            } else {
                showStatus(`Помилка: ${data.detail}`, 'error');
            }
        } catch (e) {
            const tempId = -Date.now();
            setWorkLogs(prev => [{ ...newLogPayload, id: tempId }, ...prev]);
            showStatus('Збережено (Офлайн)', 'success');
        }
    }, [currentShiftId, foremanCode, showStatus]);

    const handleDeleteLog = useCallback(async (logId: number) => {
        setWorkLogs(prev => prev.filter(log => log.id !== logId));
        if (logId > 0 && foremanCode) {
            await fetch(`/api/v1/foreman/shift/log/${logId}`, {
                method: 'DELETE',
                headers: { 'admin-code': foremanCode },
                credentials: 'include'
            }).catch(() => {});
        }
    }, [foremanCode]);

    const executeCloseShift = useCallback(async () => {
        if (!foremanCode) return;
        setModalConfig({ show: false, type: 'initial' });
        showStatus('Відправка...', 'warning');

        const attPayload = Object.entries(attendance).map(([wId, data]) => ({
            worker_id: parseInt(wId),
            is_present: data.isPresent,
            hours: data.hours === '' ? 0 : Number(data.hours),
            minutes: data.minutes || 0,
            absence_reason: data.absence_reason || null
        }));

        const logsPayload = workLogs.map(log => ({
            worker_id: log.worker_id,
            battery_name: log.battery_name,
            task_type: log.task_type,
            amount: log.amount,
            time_period: log.time_period || 'MORNING',
            is_defect: Boolean(log.is_defect)
        }));

        const payload = {
            shift_date: new Date().toISOString().split('T')[0],
            foreman_code: foremanCode,
            attendances: attPayload,
            work_logs: logsPayload
        };

        try {
            const res = await fetch(`/api/v1/foreman/sync-shift`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'admin-code': foremanCode },
                credentials: 'include',
                body: JSON.stringify(payload)
            });
            const data = await res.json().catch(() => ({}));

            if (res.ok) {
                setShiftStatus('closed');
                setSearchQuery('');
                showStatus('Звіт відправлено!', 'success');
            } else {
                showStatus(`Помилка: ${data.detail || 'Невідома помилка'}`, 'error');
            }
        } catch (err) {
            try {
                const queue: any[] = (await get('pending_shifts')) || [];
                queue.push(payload);
                await set('pending_shifts', queue);
                setShiftStatus('closed');
                setSearchQuery('');
                showStatus('Офлайн. Відправиться пізніше!', 'warning');
            } catch (idbError) {
                showStatus('Помилка пам\'яті', 'error');
            }
        }
    }, [attendance, workLogs, foremanCode, setSearchQuery, showStatus]);

    const deleteWorker = async (workerId: number, confirmed: boolean = false) => {
        if (!confirmed) return;
        try {
            const res = await fetch(`/api/v1/admin/worker/${workerId}`, { method: 'DELETE', headers: { 'admin-code': foremanCode } });
            if (res.ok) {
                setLocalWorkers(prev => prev.filter(w => w.id !== workerId));
                setInfoModalWorker(null);
                setDeleteConfirmWorkerId(null);
                showStatus('Працівника видалено', 'success');
            } else {
                const data = await res.json();
                setInfoModalWorker(null);
                setDeleteConfirmWorkerId(null);
                showStatus(`Помилка: ${data.detail}`, 'error');
            }
        } catch (e) {
            setInfoModalWorker(null);
            setDeleteConfirmWorkerId(null);
            showStatus('Помилка мережі', 'error');
        }
    };

    const availableSpecs = useMemo(() => {
        const specs = new Set<string>();
        safeWorkers.forEach(w => { if (w) specs.add(getWorkerSpec(w)); });
        const desiredOrder = Object.values(ROLE_TRANSLATIONS);
        return Array.from(specs).sort((a, b) => {
            const indexA = desiredOrder.indexOf(a);
            const indexB = desiredOrder.indexOf(b);
            return (indexA !== -1 ? indexA : 999) - (indexB !== -1 ? indexB : 999);
        });
    }, [safeWorkers]);

    // 🔥 БІГТЕХ ФІКС: РОЗУМНЕ СОРТУВАННЯ ПРАЦІВНИКІВ
    const filteredWorkers = useMemo(() => {
        let res = safeWorkers.filter((w: WorkerInfo) => {
            if (!w) return false;
            const searchMatches = (w.full_name || '').toLowerCase().includes(searchQuery.toLowerCase());
            const spec = getWorkerSpec(w);
            const filterMatches = activeFilters[spec] !== false;

            const att = attendance[w.id] || { isPresent: true, hours: 9, minutes: 0 };
            let attMatches = false;
            if (att.isPresent && showPresent) attMatches = true;
            if (!att.isPresent && showAbsent) attMatches = true;

            return searchMatches && filterMatches && attMatches;
        });

        // 🔥 СОРТУВАННЯ: Відмічені (Відсутні або змінені години) йдуть ВГОРУ!
        return res.sort((a, b) => {
            const attA = attendance[a.id] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
            const attB = attendance[b.id] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };

            // Визначаємо, чи чіпав бригадир цю людину
            const isMarkedA = (!attA.isPresent || attA.hours !== 9 || attA.minutes !== 0) ? 1 : 0;
            const isMarkedB = (!attB.isPresent || attB.hours !== 9 || attB.minutes !== 0) ? 1 : 0;

            // 1. Відмічені йдуть ВГОРУ
            if (isMarkedA !== isMarkedB) return isMarkedB - isMarkedA;

            // 2. Якщо обидва відсутні - сортуємо за типом відсутності
            if (!attA.isPresent && !attB.isPresent) {
                const reasonPriority: Record<string, number> = { 'sick': 1, 'vacation': 2, 'personal': 3, 'truancy': 4 };
                const pA = reasonPriority[attA.absence_reason || 'truancy'] || 99;
                const pB = reasonPriority[attB.absence_reason || 'truancy'] || 99;
                if (pA !== pB) return pA - pB;
            }

            // 3. За алфавітом
            return (a.full_name || '').localeCompare(b.full_name || '');
        });
    }, [safeWorkers, searchQuery, activeFilters, attendance, showPresent, showAbsent]);

    return {
        state: {
            shiftStatus, modalConfig, statusMsg, foremanStep, searchQuery, showPresent, showAbsent,
            activeFilters, selectedWorker, workLogs, attendance, safeWorkers, currentShiftId,
            infoModalWorker, deleteConfirmWorkerId
        },
        actions: {
            setModalConfig, setForemanStep, setSearchQuery, setShowPresent, setShowAbsent,
            setActiveFilters, setSelectedWorker, toggleAttendance, handleHoursChange,
            handleHoursBlur, handleMinutesChange, handleAddLog, handleDeleteLog,
            showStatus, executeCloseShift, setInfoModalWorker, deleteWorker, setDeleteConfirmWorkerId,
            setAbsenceReasonLocally,
            toggleFilter: useCallback((spec: string) => setActiveFilters((prev: Record<string, boolean>) => {
                const isCurrentlyActive = prev[spec] !== false;
                return { ...prev, [spec]: !isCurrentlyActive };
            }), [setActiveFilters])
        },
        computed: { filteredWorkers, availableSpecs }
    };
}