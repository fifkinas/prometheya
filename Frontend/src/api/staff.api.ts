import { api } from '@/api/client';

/**
 * Staff registration and label printing straight from a management dashboard.
 *
 * Both flows used to be reachable only through the wall tablet: registration
 * needed the new hire's own phone to scan a QR code inside a two-minute
 * window, and label printing needed the worker to be standing at the kiosk.
 */

export interface Specialization {
    value: string;
    label: string;
}

export interface CreatedWorker {
    id: number;
    unique_code: string;
    full_name: string;
    specialization: string | null;
}

export interface WorkerCreatePayload {
    full_name: string;
    specialization: string;
    phone?: string | null;
    email?: string | null;
}

export type PrintRole = 'welder' | 'solderer';

export const staffApi = {
    getSpecializations: async (): Promise<Specialization[]> => {
        const res = await api.get<{ status: string; data: Specialization[] }>(
            '/api/v1/admin/specializations',
        );
        return res.data || [];
    },

    createWorker: async (payload: WorkerCreatePayload): Promise<CreatedWorker> => {
        const res = await api.post<{ status: string; worker: CreatedWorker }>(
            '/api/v1/admin/workers',
            {
                full_name: payload.full_name,
                specialization: payload.specialization,
                phone: payload.phone || null,
                email: payload.email || null,
            },
        );
        return res.worker;
    },

    // `targetWorkerCode: null` means "print for myself" — the backend falls
    // back to the code in the session cookie.
    printWorkerLabels: (
        targetWorkerCode: string | null,
        role: PrintRole,
        amount: number,
        startFrom: number,
    ) =>
        api.post<{ status: string; message: string }>('/api/v1/print/mobile', {
            role,
            amount,
            start_from: startFrom,
            target_worker_code: targetWorkerCode,
        }),

    printBatteryLabels: (batteryType: string, dateStr: string, amount: number) =>
        api.post<{ status: string; message: string }>('/api/v1/print/battery', {
            battery_type: batteryType,
            date_str: dateStr,
            amount,
        }),
};
