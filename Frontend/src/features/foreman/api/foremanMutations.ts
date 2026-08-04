import { useMutation, useQueryClient } from '@tanstack/react-query';
import { foremanApi } from '@/api/foreman.api';
import type { TaskType } from '@/types';

export const useUpdateAttendanceMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: ({ shiftId, workerId, isPresent, hours, absenceReason }: { shiftId: number, workerId: number, isPresent: boolean, hours: number | string, absenceReason?: string | null }) =>
            foremanApi.updateAttendance(shiftId, workerId, isPresent, hours, absenceReason),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['foreman', 'shift', 'current'] });
        }
    });
};

export const useAddWorkLogMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: ({ shiftId, workerId, orderId, taskType, amount, timePeriod }: { shiftId: number, workerId: number, orderId: number, taskType: TaskType, amount: number, timePeriod: string }) =>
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