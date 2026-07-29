// src/api/foreman.api.ts
import { api } from './client.ts';
import type { WorkerInfo, OrderInfo, TaskType } from '@/types';

export const foremanApi = {
    // Получение базовых списков
    getWorkers: () => api.get<WorkerInfo[]>('/api/v1/foreman/workers'),
    getActiveOrders: () => api.get<OrderInfo[]>('/api/v1/foreman/orders/active'),

    // Работа со сменой
    getCurrentShift: () => api.get<any>(`/api/v1/foreman/shift/current?t=${Date.now()}`),
    closeShift: (shiftId: number) => api.post<{ status: string, detail?: string, error?: string }>(`/api/v1/foreman/shift/${shiftId}/close`),

    // Явка
    updateAttendance: (shiftId: number, workerId: number, isPresent: boolean, hours: number | string, absenceReason?: string | null) =>
        api.put(`/api/v1/foreman/shift/${shiftId}/attendance/${workerId}`, {
            is_present: isPresent,
            hours: Number(hours),
            absence_reason: absenceReason || null // 🔥 Передаємо на сервер
        }),

    // Логи работы (выработка)
    // Логи роботи (виробіток)
    addWorkLog: (shiftId: number, workerId: number, orderId: number, taskType: TaskType, amount: number, timePeriod: string) =>
        api.post<{ status: string, log_id: number }>(`/api/v1/foreman/shift/${shiftId}/log`, {
            worker_id: workerId,
            order_id: orderId,
            task_type: taskType,
            amount: amount,
            time_period: timePeriod // 🔥 ПЕРЕДАЄМО ФАЗУ ДНЯ
        }),

    deleteWorkLog: (logId: number) =>
        api.delete(`/api/v1/foreman/shift/log/${logId}`),

    // Проверка сессии
    checkSession: () => api.get<{ status: string, role: string, worker_id: string }>('/api/v1/foreman/check-session')
};