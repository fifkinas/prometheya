import { useMutation, useQueryClient } from '@tanstack/react-query';
import { foremanApi } from '@/api/foreman.api';
import type { TaskType } from '@/types';

export const useUpdateAttendanceMutation = () => {
    return useMutation({
        mutationFn: ({ shiftId, workerId, isPresent, hours, minutes, absenceReason }: { shiftId: number, workerId: number, isPresent: boolean, hours: number | string, minutes: number, absenceReason?: string | null }) =>
            foremanApi.updateAttendance(shiftId, workerId, isPresent, hours, minutes, absenceReason)
    });
};

export const useAddWorkLogMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: ({ shiftId, workerId, orderId, taskType, amount, timePeriod }: { shiftId: number, workerId: number, orderId: number | null, taskType: TaskType, amount: number, timePeriod: string }) =>
            foremanApi.addWorkLog(shiftId, workerId, orderId, taskType, amount, timePeriod),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['foreman', 'shift', 'current'] });
        }
    });
};

export const useDeleteWorkLogMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (logId: number) => foremanApi.deleteWorkLog(logId),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['foreman', 'shift', 'current'] });
        }
    });
};

// 🔥 ДОБАВЛЕНО: Мутация синхронизации
export const useSyncShiftMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (payload: any) => foremanApi.syncShift(payload),
        onSuccess: () => {
            // При успешном закрытии автоматически обновляем статус смены в UI
            queryClient.invalidateQueries({ queryKey: ['foreman', 'shift', 'current'] });
        }
    });
};

// 🔥 ДОБАВЛЕНО: Мутация удаления
export const useDeleteWorkerMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (workerId: number) => foremanApi.deleteWorker(workerId),
        onSuccess: () => {
            // Автоматически обновляем список сотрудников
            queryClient.invalidateQueries({ queryKey: ['foreman', 'workers'] });
        }
    });
};