import { useState, useEffect, useMemo, useCallback } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import type { CurrentShift, ServerAttendance, SyncShiftPayload, WorkerInfo } from '@/types';
import { get, set as setIDB } from 'idb-keyval';
import { todayLocalISO } from '@/lib/date';
import { useWorkersQuery, useCurrentShiftQuery } from '@/features/foreman/api/foremanQueries';
import {
    useUpdateAttendanceMutation,
    useSyncShiftMutation,
    useDeleteWorkerMutation,
} from '@/features/foreman/api/foremanMutations';
import { useForemanStore } from '@/store/useForemanStore';
import type { AttendanceRecord } from '@/TabletApp/components/tabs/AttendanceTab';
import { ROLE_PRIORITY } from '@/lib/roles';

export function useForemanDashboard({ foremanCode }: { foremanCode: string }) {
    const queryClient = useQueryClient();

    // STRICT READS FROM THE CACHE
    const { data: workersList = [] } = useWorkersQuery(foremanCode);
    const { data: shiftData, isError: isShiftError } = useCurrentShiftQuery(foremanCode);

    const updateAttMut = useUpdateAttendanceMutation();
    const syncShiftMut = useSyncShiftMutation();
    const deleteWorkerMut = useDeleteWorkerMutation();

    const [statusMsg, setStatusMsg] = useState<{
        text: string;
        type: 'success' | 'error' | 'warning' | '';
    }>({ text: '', type: '' });

    const {
        searchQuery,
        showPresent,
        showAbsent,
        activeFilters,
        setModalConfig,
        setInfoModalWorker,
        setDeleteConfirmWorkerId,
    } = useForemanStore();

    const safeWorkers = useMemo(
        () => (Array.isArray(workersList) ? workersList : []),
        [workersList],
    );
    const showStatus = useCallback(
        (text: string, type: 'success' | 'error' | 'warning' | '') => setStatusMsg({ text, type }),
        [],
    );

    const shiftStatus = shiftData?.shift_status || 'draft';
    const currentShiftId = shiftData?.shift_id || null;

    // Read attendance STRAIGHT from the React Query cache
    const attendance = useMemo(() => {
        const cloudAtt: Record<number, AttendanceRecord> = {};
        if (shiftData?.attendances) {
            shiftData.attendances.forEach((a: ServerAttendance) => {
                cloudAtt[a.worker_id] = {
                    isPresent: a.is_present,
                    hours: a.hours,
                    minutes: a.minutes || 0,
                    absence_reason: a.absence_reason || null,
                };
            });
        }
        return cloudAtt;
    }, [shiftData]);

    useEffect(() => {
        if (statusMsg.text && statusMsg.type === 'success') {
            const timer = setTimeout(() => setStatusMsg({ text: '', type: '' }), 4000);
            return () => clearTimeout(timer);
        }
    }, [statusMsg]);

    // A derived value rather than an effect: a shift that failed to load is simply
    // another state of the same status line. The effect that wrote it into state
    // caused an extra cascading render and bought nothing.
    const visibleStatus = useMemo(
        () =>
            isShiftError && !statusMsg.text
                ? { text: 'Помилка завантаження зміни', type: 'error' as const }
                : statusMsg,
        [isShiftError, statusMsg],
    );

    // OPTIMISTIC UPDATE (the UI changes before the server answers)
    const updateCacheOptimistically = useCallback(
        (workerId: number, updater: (prev: AttendanceRecord) => AttendanceRecord) => {
            queryClient.setQueryData<CurrentShift>(['foreman', 'shift', 'current'], (oldData) => {
                if (!oldData) return oldData;
                const attendances = oldData.attendances || [];

                const exists = attendances.some((a) => a.worker_id === workerId);
                const newAttendances = exists
                    ? [...attendances]
                    : [
                          ...attendances,
                          {
                              worker_id: workerId,
                              is_present: true,
                              hours: 9,
                              minutes: 0,
                              absence_reason: null,
                          },
                      ];

                return {
                    ...oldData,
                    attendances: newAttendances.map((a) => {
                        if (a.worker_id === workerId) {
                            const currentMapped: AttendanceRecord = {
                                isPresent: a.is_present,
                                hours: a.hours,
                                minutes: a.minutes || 0,
                                absence_reason: a.absence_reason || null,
                            };
                            const updatedMapped = updater(currentMapped);
                            return {
                                ...a,
                                is_present: updatedMapped.isPresent,
                                hours: updatedMapped.hours,
                                minutes: updatedMapped.minutes,
                                absence_reason: updatedMapped.absence_reason,
                            };
                        }
                        return a;
                    }),
                };
            });
        },
        [queryClient],
    );

    const toggleAttendance = useCallback(
        (workerId: number) => {
            // Management gets no auto-created row anymore, so a roster entry can
            // have no attendance record at all. The optimistic updater seeds a
            // present-9h default for a missing row, so flipping `current` here
            // would turn the very first tap into an absence. First touch on an
            // unmarked worker therefore records presence; only a real record flips.
            const isUnmarked = !attendance[workerId];
            let newData: AttendanceRecord | undefined;
            updateCacheOptimistically(workerId, (current) => {
                const newIsPresent = isUnmarked ? true : !current.isPresent;
                newData = {
                    isPresent: newIsPresent,
                    hours: newIsPresent ? 9 : 0,
                    minutes: 0,
                    absence_reason: null,
                };
                return newData;
            });
            if (currentShiftId && newData) {
                updateAttMut.mutate({
                    shiftId: currentShiftId,
                    workerId,
                    ...newData,
                    absenceReason: newData.absence_reason,
                });
            }
        },
        [attendance, currentShiftId, updateAttMut, updateCacheOptimistically],
    );

    const setAbsenceReasonLocally = useCallback(
        (workerId: number, reason: string) => {
            let newData: AttendanceRecord | undefined;
            updateCacheOptimistically(workerId, (current) => {
                newData = {
                    ...current,
                    isPresent: false,
                    hours: 0,
                    minutes: 0,
                    absence_reason: reason,
                };
                return newData;
            });
            if (currentShiftId && newData) {
                updateAttMut.mutate({
                    shiftId: currentShiftId,
                    workerId,
                    ...newData,
                    absenceReason: newData.absence_reason,
                });
            }
        },
        [currentShiftId, updateAttMut, updateCacheOptimistically],
    );

    const handleHoursChange = useCallback(
        (workerId: number, value: string) => {
            updateCacheOptimistically(workerId, (current) => {
                const newHours: number | string =
                    value !== '' ? Math.min(parseInt(value.replace(/\D/g, ''), 10) || 0, 24) : '';
                return { ...current, hours: newHours };
            });
        },
        [updateCacheOptimistically],
    );

    const handleHoursBlur = useCallback(
        (workerId: number) => {
            let newData: AttendanceRecord | undefined;
            updateCacheOptimistically(workerId, (current) => {
                newData = { ...current, hours: current.hours === '' ? 0 : current.hours };
                return newData;
            });
            if (currentShiftId && newData) {
                updateAttMut.mutate({
                    shiftId: currentShiftId,
                    workerId,
                    ...newData,
                    absenceReason: newData.absence_reason,
                });
            }
        },
        [currentShiftId, updateAttMut, updateCacheOptimistically],
    );

    const handleMinutesChange = useCallback(
        (workerId: number, value: number) => {
            let newData: AttendanceRecord | undefined;
            updateCacheOptimistically(workerId, (current) => {
                newData = { ...current, minutes: value };
                return newData;
            });
            if (currentShiftId && newData) {
                updateAttMut.mutate({
                    shiftId: currentShiftId,
                    workerId,
                    ...newData,
                    absenceReason: newData.absence_reason,
                });
            }
        },
        [currentShiftId, updateAttMut, updateCacheOptimistically],
    );

    const executeCloseShift = useCallback(async () => {
        if (!foremanCode) return;
        setModalConfig({ show: false, type: null });
        showStatus('Збереження...', 'warning');

        const attPayload = Object.entries(attendance).map(([wId, data]) => ({
            worker_id: parseInt(wId),
            is_present: data.isPresent,
            hours: data.hours === '' ? 0 : Number(data.hours),
            minutes: data.minutes || 0,
            absence_reason: data.absence_reason || null,
        }));

        const payload: SyncShiftPayload = {
            shift_date: todayLocalISO(),
            foreman_code: foremanCode,
            attendances: attPayload,
            work_logs: [],
        };

        try {
            await syncShiftMut.mutateAsync(payload);
            useForemanStore.getState().setSearchQuery('');
            showStatus('Успішно збережено!', 'success');
        } catch {
            try {
                const queue: SyncShiftPayload[] = (await get('pending_shifts')) || [];
                queue.push(payload);
                await setIDB('pending_shifts', queue);
                queryClient.setQueryData<CurrentShift>(['foreman', 'shift', 'current'], (old) =>
                    old ? { ...old, shift_status: 'closed' as const } : old,
                );
                useForemanStore.getState().setSearchQuery('');
                showStatus('Збережено локально!', 'warning');
            } catch {
                showStatus('Критична помилка', 'error');
            }
        }
    }, [attendance, foremanCode, setModalConfig, showStatus, syncShiftMut, queryClient]);

    const deleteWorker = async (workerId: number, confirmed = false) => {
        if (!confirmed) return;
        try {
            await deleteWorkerMut.mutateAsync(workerId);
            setInfoModalWorker(null);
            setDeleteConfirmWorkerId(null);
            showStatus('Співробітника видалено', 'success');
        } catch (e) {
            setInfoModalWorker(null);
            setDeleteConfirmWorkerId(null);
            // ApiError has already pulled `detail` out of the FastAPI response; the
            // e.response.data.detail path (axios style) never existed here.
            const detail = e instanceof Error ? e.message : 'Помилка видалення';
            showStatus(`Помилка: ${detail}`, 'error');
        }
    };

    const availableSpecs = useMemo(() => {
        const specs = new Set<string>();
        safeWorkers.forEach((w) => {
            if (w) specs.add(w.specialization || '');
        });
        return Array.from(specs).sort(
            (a, b) => (ROLE_PRIORITY[a] || 99) - (ROLE_PRIORITY[b] || 99),
        );
    }, [safeWorkers]);

    const filteredWorkers = useMemo(() => {
        const res = safeWorkers.filter((w: WorkerInfo) => {
            if (!w || w.is_hidden) return false;
            if (searchQuery && !w.full_name?.toLowerCase().includes(searchQuery.toLowerCase()))
                return false;
            const spec = w.specialization || '';
            if (!activeFilters[spec]) return false;
            const att = attendance[w.id] || { isPresent: true };
            if (!att.isPresent && !showAbsent) return false;
            if (att.isPresent && !showPresent) return false;
            return true;
        });
        return res.sort((a, b) => {
            const pA = ROLE_PRIORITY[a.specialization || ''] || 99;
            const pB = ROLE_PRIORITY[b.specialization || ''] || 99;
            if (pA !== pB) return pA - pB;
            return (a.full_name || '').localeCompare(b.full_name || '');
        });
    }, [safeWorkers, searchQuery, activeFilters, attendance, showPresent, showAbsent]);

    return {
        state: { shiftStatus, statusMsg: visibleStatus, attendance, currentShiftId },
        actions: {
            toggleAttendance,
            handleHoursChange,
            handleHoursBlur,
            handleMinutesChange,
            showStatus,
            executeCloseShift,
            setAbsenceReasonLocally,
            deleteWorker,
        },
        computed: { filteredWorkers, availableSpecs },
    };
}
