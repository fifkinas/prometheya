import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';
import type {
    BatteryOption,
    CurrentShift,
    OrderInfo,
    SyncShiftPayload,
    TaskType,
    WorkerInfo,
} from '@/types';

// --- Read-only shift report ------------------------------------------------
// Opened from a Telegram link by a foreman checking someone else's numbers.

export const ReadonlyAttendanceSchema = z.object({
    id: z.number(),
    worker_name: z.string(),
    role: z.string(),
    is_present: z.boolean(),
    hours: z.number(),
    minutes: z.number(),
    absence_reason: z.string().nullable(),
});

export const ReadonlyWorkLogSchema = z.object({
    id: z.number(),
    worker_name: z.string(),
    // Not `order_number`: the foreman panel does not use production orders and
    // identifies work by battery. The screen printed `wl.order_number` for
    // months, which was always undefined.
    battery_name: z.string(),
    task_type: z.string(),
    amount: z.number(),
    time_period: z.string(),
    is_defect: z.boolean(),
});

export const ReadonlyShiftSchema = z.object({
    status: z.string(),
    foreman_name: z.string(),
    submitted_at: z.string().nullable(),
    attendances: z.array(ReadonlyAttendanceSchema),
    work_logs: z.array(ReadonlyWorkLogSchema),
});
export type ReadonlyShift = z.infer<typeof ReadonlyShiftSchema>;

export interface AuthRequestResponse {
    status: string;
    poll_token: string;
    detail?: string;
}

export const foremanApi = {
    getWorkers: () => api.get<WorkerInfo[]>('/api/v1/foreman/workers'),

    getCurrentShift: () => api.get<CurrentShift>(`/api/v1/foreman/shift/current?t=${Date.now()}`),

    getActiveOrders: () => api.get<OrderInfo[]>('/api/v1/foreman/orders/active'),

    closeShift: (shiftId: number) =>
        api.post<{ status: string; detail?: string; error?: string }>(
            `/api/v1/foreman/shift/${shiftId}/close`,
        ),

    updateAttendance: (
        shiftId: number,
        workerId: number,
        isPresent: boolean,
        hours: number | string,
        minutes: number,
        absenceReason?: string | null,
    ) =>
        api.put(`/api/v1/foreman/shift/${shiftId}/attendance/${workerId}`, {
            is_present: isPresent,
            hours: Number(hours),
            minutes,
            absence_reason: absenceReason || null,
        }),

    // battery_name and is_defect are part of the payload on purpose: the backend
    // stores both, and for months the client sent neither — every entry landed as
    // battery "Невідомо" with is_defect NULL, so reports lost the battery column
    // and the defect flow saved nothing (ledger A-23/A-24).
    addWorkLog: (params: {
        shiftId: number;
        workerId: number;
        orderId: number | null;
        batteryName: string;
        taskType: TaskType;
        amount: number;
        timePeriod: string;
        isDefect?: boolean;
    }) =>
        api.post<{ status: string; log_id: number }>(
            `/api/v1/foreman/shift/${params.shiftId}/log`,
            {
                worker_id: params.workerId,
                order_id: params.orderId,
                battery_name: params.batteryName,
                task_type: params.taskType,
                amount: params.amount,
                time_period: params.timePeriod,
                is_defect: params.isDefect ?? false,
            },
        ),

    deleteWorkLog: (logId: number) => api.delete(`/api/v1/foreman/shift/log/${logId}`),

    checkSession: () =>
        // Kiosks sit behind an aggressive service worker cache; a stale answer
        // here would let a logged-out tablet look logged in.
        api.get<{ status: string; role: string; worker_id: string; detail?: string }>(
            '/api/v1/foreman/check-session',
            { cache: 'no-store', params: { t: Date.now() } },
        ),

    // 🔥 ADDED: shift sync/close (IDOR fixed)
    syncShift: (payload: SyncShiftPayload) =>
        api.post<{ status: string; detail?: string }>('/api/v1/foreman/sync-shift', payload),

    // 🔥 ADDED: worker deletion (IDOR fixed)
    deleteWorker: (workerId: number) =>
        api.delete<{ status: string; detail?: string }>(`/api/v1/admin/worker/${workerId}`),

    getActiveBatteries: () => api.get<BatteryOption[]>('/api/v1/foreman/batteries/active'),

    // --- Management login: password, then Telegram approval ---------------
    // The two tokens are deliberately different values. `poll_token` only asks
    // "has it been approved yet"; the secret that actually approves the login
    // is sent to the Telegram DM and never touches this device.

    requestAuth: (foremanCode: string, pinCode: string) =>
        api.post<AuthRequestResponse>('/api/v1/foreman/request-auth', {
            foreman_code: foremanCode,
            pin_code: pinCode,
        }),

    getAuthStatus: (pollToken: string) =>
        api.get<{ status: string }>(`/api/v1/foreman/auth-status/${encodeURIComponent(pollToken)}`),

    confirmAuth: (confirmToken: string) =>
        api.post<{ status: string; detail?: string }>(
            `/api/v1/foreman/confirm-auth/${encodeURIComponent(confirmToken)}`,
        ),

    // --- Shift report shared with other foremen ---------------------------

    getReadonlyShift: async (shiftId: string | number): Promise<ReadonlyShift> => {
        const data = await api.get<unknown>(`/api/v1/foreman/shift/${shiftId}/readonly`);
        return validate(ReadonlyShiftSchema, data, 'foreman/shift/readonly');
    },

    complain: (shiftId: string | number, text: string) =>
        api.post<{ status: string }>(`/api/v1/foreman/shift/${shiftId}/complain`, { text }),
};
