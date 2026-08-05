import { z } from 'zod';
import { api } from './client'; // Убрал .ts на конце, сборщики это больше любят

// ==========================================
// 🛡️ ZOD СХЕМИ (ЕТАП 5: СТРОГА ПЕРЕВІРКА В РЕАЛЬНОМУ ЧАСІ)
// ==========================================

export const MaterialSchema = z.object({
    id: z.number(),
    name: z.string(),
    current_stock: z.number(),
    unit: z.string(),
});
export type Material = z.infer<typeof MaterialSchema>;

export const BatterySpecSchema = z.object({
    id: z.number(),
    battery_name: z.string(),
    material_name: z.string(),
    unit: z.string(),
    quantity_per_unit: z.number(),
});
export type BatterySpec = z.infer<typeof BatterySpecSchema>;

// ==========================================
// 📝 СТАНДАРТНІ TS ІНТЕРФЕЙСИ (ДЛЯ ДАШБОРДІВ)
// ==========================================

export interface ShiftLiveStatus {
    foreman_id: number;
    foreman_name: string;
    shift_id: number | null;
    status: 'not_started' | 'draft' | 'closed' | 'exported';
    submitted_at: string;
}

export interface PrintMatrixItem {
    author: string;
    printed_for: { target: string; amount: number }[];
    total_by_author: number;
}

export interface DirectorAnalytics {
    global_trends: { today: number; last_3_days: number; last_7_days: number; };
    worker_totals: Record<string, { total: number; roles: Record<string, number> }>;
    print_matrix: PrintMatrixItem[];
}

export interface LiveAttendanceMark {
    att_id: number;
    foreman: string;
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason?: string | null;
    submitted_at?: number;
}

export interface LiveAttendanceRow {
    worker_name: string;
    specialization: string;
    marks: LiveAttendanceMark[];
    has_conflict: boolean;
}

export interface DirectorAttendanceUpdate {
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason: string | null;
}

// ==========================================
// 🚀 API КЛІЄНТ ДИРЕКТОРА (БЕЗ УРАЗЛИВОСТЕЙ)
// ==========================================

export const directorApi = {
    // --- АНАЛІТИКА ТА ДАШБОРДИ ---
    // Більше ніяких adminCode в параметрах! Сервер сам зрозуміє хто це по HttpOnly Cookie

    getLiveShifts: () =>
        api.get<{ status: string; data: ShiftLiveStatus[] }>('/api/v1/director/shifts/live'),

    getAnalytics: () =>
        api.get<DirectorAnalytics & { status: string }>('/api/v1/director/analytics/prints'),

    getLiveAttendance: (dateStr: string) =>
        api.get<{ status: string; is_empty: boolean; data: LiveAttendanceRow[] }>(`/api/v1/director/shifts/live-attendance?date=${dateStr}`),

    getPhasesAnalytics: () =>
        api.get<{ status: string; data: { name: string; Кількість: number }[] }>('/api/v1/director/analytics/phases'),

    overrideAttendance: (attId: number, data: DirectorAttendanceUpdate) =>
        api.put<{ status: string; message: string }>(`/api/v1/director/attendance/${attId}/override`, data),

    // --- 📦 СКЛАД 2.0 ТА СПЕЦИФІКАЦІЇ (WMS) З ZOD ВАЛІДАЦІЄЮ ---

    getMaterials: async (): Promise<Material[]> => {
        const rawData = await api.get<unknown>('/api/v1/director/materials');
        return z.array(MaterialSchema).parse(rawData);
    },

    createMaterial: (name: string, unit: string, initialStock: number) =>
        api.post('/api/v1/director/materials', { name, unit, initial_stock: initialStock }),

    addTransaction: (materialId: number, amount: number, type: 'IN' | 'OUT', comment: string, targetForemanId?: number) =>
        api.post('/api/v1/director/transaction', { material_id: materialId, amount, tx_type: type, comment, target_foreman_id: targetForemanId }),

    getSpecs: async (): Promise<BatterySpec[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/specs');
        return z.array(BatterySpecSchema).parse(res.data);
    },

    addSpec: (batteryName: string, materialId: number, quantity: number) =>
        api.post('/api/v1/director/specs', { battery_name: batteryName, material_id: materialId, quantity_per_unit: quantity }),
};