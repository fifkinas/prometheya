import { api } from '@/api/client';
import type { WorkerInfo, OrderInfo, TaskType } from '@/types';

export const foremanApi = {
    getWorkers: () =>
        api.get<WorkerInfo[]>('/api/v1/foreman/workers'),

    getCurrentShift: () =>
        api.get<any>(`/api/v1/foreman/shift/current?t=${Date.now()}`),

    getActiveOrders: () =>
        api.get<OrderInfo[]>('/api/v1/foreman/orders/active'),

    closeShift: (shiftId: number) =>
        api.post<{ status: string, detail?: string, error?: string }>(`/api/v1/foreman/shift/${shiftId}/close`),

    updateAttendance: (shiftId: number, workerId: number, isPresent: boolean, hours: number | string, minutes: number, absenceReason?: string | null) =>
        api.put(`/api/v1/foreman/shift/${shiftId}/attendance/${workerId}`, {
            is_present: isPresent,
            hours: Number(hours),
            minutes: Number(minutes),
            absence_reason: absenceReason || null
        }),

    addWorkLog: (shiftId: number, workerId: number, orderId: number | null, taskType: TaskType, amount: number, timePeriod: string) =>
        api.post<{ status: string, log_id: number }>(`/api/v1/foreman/shift/${shiftId}/log`, {
            worker_id: workerId,
            order_id: orderId,
            task_type: taskType,
            amount: amount,
            time_period: timePeriod
        }),

    deleteWorkLog: (logId: number) =>
        api.delete(`/api/v1/foreman/shift/log/${logId}`),

    checkSession: () =>
        api.get<{ status: string, role: string, worker_id: string }>('/api/v1/foreman/check-session'),

    // 🔥 ДОБАВЛЕНО: Синхронизация/закрытие смены (IDOR исправлен)
    syncShift: (payload: any) =>
        api.post<{ status: string, detail?: string }>('/api/v1/foreman/sync-shift', payload),

    // 🔥 ДОБАВЛЕНО: Удаление сотрудника (IDOR исправлен)
    deleteWorker: (workerId: number) =>
        api.delete<{ status: string, detail?: string }>(`/api/v1/admin/worker/${workerId}`),

    getActiveBatteries: () =>
        api.get<any[]>('/api/v1/foreman/batteries/active'),
};