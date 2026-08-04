import { api } from './client.ts';
import type { WorkerInfo, OrderInfo, TaskType } from '@/types';

// Хелпер для подстановки токена бригадира
const getHeaders = (code: string) => ({ headers: { 'admin-code': code } });

export const foremanApi = {
    // 1. Обновленные GET-запросы с передачей кода
    getWorkers: (code: string) =>
        api.get<WorkerInfo[]>('/api/v1/foreman/workers', getHeaders(code)),

    getCurrentShift: (code: string) =>
        api.get<any>(`/api/v1/foreman/shift/current?t=${Date.now()}`, getHeaders(code)),

    // Остальные методы пока оставляем без изменений
    getActiveOrders: () => api.get<OrderInfo[]>('/api/v1/foreman/orders/active'),
    closeShift: (shiftId: number) => api.post<{ status: string, detail?: string, error?: string }>(`/api/v1/foreman/shift/${shiftId}/close`),
    updateAttendance: (shiftId: number, workerId: number, isPresent: boolean, hours: number | string, absenceReason?: string | null) =>
        api.put(`/api/v1/foreman/shift/${shiftId}/attendance/${workerId}`, { is_present: isPresent, hours: Number(hours), absence_reason: absenceReason || null }),
    addWorkLog: (shiftId: number, workerId: number, orderId: number, taskType: TaskType, amount: number, timePeriod: string) =>
        api.post<{ status: string, log_id: number }>(`/api/v1/foreman/shift/${shiftId}/log`, { worker_id: workerId, order_id: orderId, task_type: taskType, amount: amount, time_period: timePeriod }),
    deleteWorkLog: (logId: number) => api.delete(`/api/v1/foreman/shift/log/${logId}`),
    checkSession: () => api.get<{ status: string, role: string, worker_id: string }>('/api/v1/foreman/check-session')
};