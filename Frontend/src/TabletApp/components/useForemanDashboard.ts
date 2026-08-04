import { useState, useEffect, useMemo, useCallback } from 'react';
import type { WorkerInfo, WorkLogItem, TaskType } from '@/types';
import { get, set as setIDB } from 'idb-keyval';
import { useWorkersQuery, useCurrentShiftQuery } from '@/features/foreman/api/foremanQueries';
import { useAddWorkLogMutation, useDeleteWorkLogMutation } from '@/features/foreman/api/foremanMutations';
import { useForemanStore } from '@/store/useForemanStore';

export const ROLE_PRIORITY: Record<string, number> = {
    'director': 1, 'super_admin': 2, 'hr': 3, 'shift_supervisor': 4, 'sub_admin': 5,
    'group_leader': 6, 'industrial_engineer': 7, 'product_engineer': 8,
    'senior_solderer': 9, 'senior_welder': 10, 'solderer': 11, 'welder': 12,
    'assembler': 13, 'preparator': 14, 'feeder': 15, 'packer': 16,
    'handyman': 17, 'trainee': 18, 'student': 19
};

export const ROLE_TRANSLATIONS: Record<string, string> = {
    'solderer': 'Пайщик', 'welder': 'Сварщик', 'handyman': 'Різноробочий',
    'packer': 'Упаковщик', 'preparator': 'Препаратор', 'feeder': 'Фідер',
    'assembler': 'Збірка', 'trainee': 'Стажер', 'student': 'Студент',
    'senior_solderer': 'Ст. пайщик', 'senior_welder': 'Ст. сварщик',
    'group_leader': 'Груп лідер', 'shift_supervisor': 'Керівник зміни', 'director': 'Директор'
};

export const getWorkerSpec = (w: any): string => {
    if (!w || !w.specialization) return 'Без посади';
    return ROLE_TRANSLATIONS[w.specialization] || 'Без посади';
};

export const getShortSpecName = (spec: string): string => {
    const words = spec.split(' ');
    if (words.length === 2) return `${words[0][0].toUpperCase()}. ${words[1].charAt(0).toUpperCase() + words[1].slice(1)}`;
    if (words.length > 2) return words.map(w => w[0].toUpperCase()).join('');
    return spec;
};

export function useForemanDashboard({ foremanCode }: { foremanCode: string }) {
    const { data: workersList = [] } = useWorkersQuery(foremanCode);
    const { data: shiftData, isSuccess: isShiftLoaded, isError: isShiftError } = useCurrentShiftQuery(foremanCode);

    const addWorkLogMut = useAddWorkLogMutation();
    const deleteWorkLogMut = useDeleteWorkLogMutation();

    const [currentShiftId, setCurrentShiftId] = useState<number | null>(null);
    const [shiftStatus, setShiftStatus] = useState<'draft' | 'closed' | 'exported'>('draft');

    const [attendance, setAttendance] = useState<Record<number, any>>({});
    const [workLogs, setWorkLogs] = useState<(WorkLogItem & { id?: number })[]>([]);
    const [statusMsg, setStatusMsg] = useState<{ text: string; type: 'success' | 'error' | 'warning' | '' }>({ text: '', type: '' });

    const {
        searchQuery, showPresent, showAbsent, activeFilters, selectedWorkerId,
        setSelectedWorkerId, setModalConfig, setInfoModalWorker, setDeleteConfirmWorkerId
    } = useForemanStore();

    const safeWorkers = useMemo(() => Array.isArray(workersList) ? workersList : [], [workersList]);

    const showStatus = useCallback((text: string, type: 'success' | 'error' | 'warning' | '') => setStatusMsg({ text, type }), []);

    useEffect(() => {
        if (statusMsg.text && statusMsg.type === 'success') {
            const timer = setTimeout(() => setStatusMsg({ text: '', type: '' }), 4000);
            return () => clearTimeout(timer);
        }
    }, [statusMsg]);

    useEffect(() => {
        if (isShiftError) return showStatus('Помилка завантаження зміни', 'error');
        if (isShiftLoaded && shiftData && shiftData.status === 'success') {
            setCurrentShiftId(shiftData.shift_id);
            setShiftStatus(shiftData.shift_status || 'draft');
            const cloudAtt: Record<number, any> = {};
            if (Array.isArray(shiftData.attendances)) {
                shiftData.attendances.forEach((a: any) => {
                    cloudAtt[a.worker_id] = { isPresent: a.is_present, hours: a.hours, minutes: a.minutes || 0, absence_reason: a.absence_reason || null };
                });
            }
            setAttendance(cloudAtt);
            if (Array.isArray(shiftData.work_logs)) {
                setWorkLogs(shiftData.work_logs.map((l: any) => ({ ...l, battery_name: l.battery_name || 'Невідомо', time_period: l.time_period || 'MORNING', is_defect: l.is_defect || false })));
            }
        }
    }, [shiftData, isShiftLoaded, isShiftError, showStatus]);

    useEffect(() => {
        if (safeWorkers.length > 0 && isShiftLoaded && safeWorkers[0]?.id && !selectedWorkerId) setSelectedWorkerId(String(safeWorkers[0].id));
    }, [safeWorkers, isShiftLoaded, selectedWorkerId, setSelectedWorkerId]);

    // 🔥 ФІКС 1: ПОВНІСТЮ ПРИБРАНО АВТОЗБЕРЕЖЕННЯ (updateAttendanceMut.mutate)
    const toggleAttendance = useCallback((workerId: number) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
            const newIsPresent = !current.isPresent;
            return { ...prev, [workerId]: { isPresent: newIsPresent, hours: newIsPresent ? 9 : 0, minutes: 0, absence_reason: null } };
        });
    }, []);

    const setAbsenceReasonLocally = useCallback((workerId: number, reason: string) => {
        setAttendance(prev => ({ ...prev, [workerId]: { ...(prev[workerId] || {}), isPresent: false, hours: 0, minutes: 0, absence_reason: reason } }));
    }, []);

    const handleHoursChange = useCallback((workerId: number, value: string) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
            let newHours: number | string = value !== '' ? Math.min(parseInt(value.replace(/\D/g, ''), 10) || 0, 24) : '';
            return { ...prev, [workerId]: { ...current, hours: newHours } };
        });
    }, []);

    const handleHoursBlur = useCallback((workerId: number) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
            return { ...prev, [workerId]: { ...current, hours: current.hours === '' ? 0 : current.hours } };
        });
    }, []);

    const handleMinutesChange = useCallback((workerId: number, value: number) => {
        setAttendance(prev => {
            const current = prev[workerId] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
            return { ...prev, [workerId]: { ...current, minutes: value } };
        });
    }, []);

    const handleAddLog = useCallback((workerId: number, batteryName: string, taskType: TaskType, amount: number, timePeriod: 'MORNING' | 'AFTERNOON' | 'EVENING', isDefect: boolean = false) => {
        if (!currentShiftId || !foremanCode) return;
        const newLogPayload = { worker_id: workerId, battery_name: batteryName, task_type: taskType, amount: amount, time_period: timePeriod, is_defect: isDefect };
        addWorkLogMut.mutate({ shiftId: currentShiftId, workerId, orderId: 0, taskType, amount, timePeriod } as any, {
            onSuccess: (data: any) => {
                if (data.status === 'success') {
                    setWorkLogs(prev => [{ ...newLogPayload, id: data.log_id }, ...prev]);
                    showStatus(isDefect ? 'Брак записано' : 'Успішно додано', isDefect ? 'error' : 'success');
                } else showStatus(`Помилка: ${data.detail}`, 'error');
            },
            onError: () => {
                setWorkLogs(prev => [{ ...newLogPayload, id: -Date.now() }, ...prev]);
                showStatus('Збережено (Офлайн)', 'success');
            }
        });
    }, [currentShiftId, foremanCode, showStatus, addWorkLogMut]);

    const handleDeleteLog = useCallback(async (logId: number) => {
        setWorkLogs(prev => prev.filter(log => log.id !== logId));
        if (logId > 0) deleteWorkLogMut.mutate(logId);
    }, [deleteWorkLogMut]);

    const executeCloseShift = useCallback(async () => {
        if (!foremanCode) return;
        setModalConfig({ show: false, type: null });
        showStatus('Відправка...', 'warning');

        const attPayload = Object.entries(attendance).map(([wId, data]) => ({
            worker_id: parseInt(wId), is_present: data.isPresent,
            hours: data.hours === '' ? 0 : Number(data.hours), minutes: data.minutes || 0, absence_reason: data.absence_reason || null
        }));

        const logsPayload = workLogs.map(log => ({
            worker_id: log.worker_id, battery_name: log.battery_name, task_type: log.task_type,
            amount: log.amount, time_period: log.time_period || 'MORNING', is_defect: Boolean(log.is_defect)
        }));

        const payload = { shift_date: new Date().toISOString().split('T')[0], foreman_code: foremanCode, attendances: attPayload, work_logs: logsPayload };

        try {
            const res = await fetch(`/api/v1/foreman/sync-shift`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'admin-code': foremanCode }, credentials: 'include', body: JSON.stringify(payload) });
            const data = await res.json().catch(() => ({}));
            if (res.ok) {
                setShiftStatus('closed');
                useForemanStore.getState().setSearchQuery('');
                showStatus('Звіт відправлено!', 'success');
            } else showStatus(`Помилка: ${data.detail || 'Невідома помилка'}`, 'error');
        } catch (err) {
            try {
                const queue: any[] = (await get('pending_shifts')) || [];
                queue.push(payload);
                await setIDB('pending_shifts', queue);
                setShiftStatus('closed');
                showStatus('Офлайн. Відправиться пізніше!', 'warning');
            } catch { showStatus('Помилка пам\'яті', 'error'); }
        }
    }, [attendance, workLogs, foremanCode, setModalConfig, showStatus]);

    const deleteWorker = async (workerId: number, confirmed: boolean = false) => {
        if (!confirmed) return;
        try {
            const res = await fetch(`/api/v1/admin/worker/${workerId}`, { method: 'DELETE', headers: { 'admin-code': foremanCode } });
            if (res.ok) {
                setInfoModalWorker(null); setDeleteConfirmWorkerId(null); showStatus('Працівника видалено', 'success');
            } else {
                const data = await res.json();
                setInfoModalWorker(null); setDeleteConfirmWorkerId(null); showStatus(`Помилка: ${data.detail}`, 'error');
            }
        } catch (e) {
            setInfoModalWorker(null); setDeleteConfirmWorkerId(null); showStatus('Помилка мережі', 'error');
        }
    };

    const availableSpecs = useMemo(() => {
        const specs = new Set<string>();
        safeWorkers.forEach((w: any) => { if (w) specs.add(w.specialization || ''); });
        return Array.from(specs).sort((a, b) => (ROLE_PRIORITY[a] || 99) - (ROLE_PRIORITY[b] || 99));
    }, [safeWorkers]);

    const filteredWorkers = useMemo(() => {
        let res = safeWorkers.filter((w: WorkerInfo) => {
            if (!w || w.is_hidden) return false;
            if (searchQuery && !w.full_name?.toLowerCase().includes(searchQuery.toLowerCase())) return false;
            const spec = w.specialization || '';
            if (activeFilters[spec] === false) return false;
            const att = attendance[w.id] || { isPresent: true };
            if (!att.isPresent && !showAbsent) return false;
            if (att.isPresent && !showPresent) return false;
            return true;
        });

        // 🔥 ФІКС 2: ПРИБРАНО СТРИБКИ. Тепер сортується ЗАВЖДИ стабільно: Посада -> Ім'я.
        return res.sort((a, b) => {
            const pA = ROLE_PRIORITY[a.specialization || ''] || 99;
            const pB = ROLE_PRIORITY[b.specialization || ''] || 99;
            if (pA !== pB) return pA - pB;
            return (a.full_name || '').localeCompare(b.full_name || '');
        });
    }, [safeWorkers, searchQuery, activeFilters, attendance, showPresent, showAbsent]);

    return {
        state: { shiftStatus, statusMsg, workLogs, attendance, currentShiftId },
        actions: { toggleAttendance, handleHoursChange, handleHoursBlur, handleMinutesChange, handleAddLog, handleDeleteLog, showStatus, executeCloseShift, setAbsenceReasonLocally, deleteWorker },
        computed: { filteredWorkers, availableSpecs }
    };
}