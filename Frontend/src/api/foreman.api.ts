import { api } from './client'; // Убрали расширение .ts
import type { WorkerInfo, OrderInfo, TaskType } from '@/types';

export const foremanApi = {
    // 1. Базові GET-запити (БЕЗ admin-code!)
    getWorkers: () =>
        api.get<WorkerInfo[]>('/api/v1/foreman/workers'),

    getCurrentShift: () =>
        api.get<any>(`/api/v1/foreman/shift/current?t=${Date.now()}`),

    // 2. Операції зі зміною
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

    addWorkLog: (shiftId: number, workerId: number, orderId: number, taskType: TaskType, amount: number, timePeriod: string) =>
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
        api.get<{ status: string, role: string, worker_id: string }>('/api/v1/foreman/check-session')
};