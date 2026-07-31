import { z } from 'zod';
import { api } from './client.ts';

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
// 🚀 API КЛІЄНТ ДИРЕКТОРА
// ==========================================

// Helper для оптимізації коду (щоб не дублювати об'єкт з токеном)
const getHeaders = (adminCode: string) => ({ headers: { 'admin-code': adminCode } });

export const directorApi = {
    // --- АНАЛІТИКА ТА ДАШБОРДИ ---
    getLiveShifts: (adminCode: string) =>
        api.get<{ status: string; data: ShiftLiveStatus[] }>('/api/v1/director/shifts/live', getHeaders(adminCode)),

    getAnalytics: (adminCode: string) =>
        api.get<DirectorAnalytics & { status: string }>('/api/v1/director/analytics/prints', getHeaders(adminCode)),

    getLiveAttendance: (adminCode: string, dateStr: string) =>
        api.get<{ status: string; is_empty: boolean; data: LiveAttendanceRow[] }>(`/api/v1/director/shifts/live-attendance?date=${dateStr}`, getHeaders(adminCode)),

    getPhasesAnalytics: (adminCode: string) =>
        api.get<{ status: string; data: { name: string; Кількість: number }[] }>('/api/v1/director/analytics/phases', getHeaders(adminCode)),

    overrideAttendance: (adminCode: string, attId: number, data: DirectorAttendanceUpdate) =>
        api.put<{ status: string; message: string }>(`/api/v1/director/attendance/${attId}/override`, data, getHeaders(adminCode)),

    // --- 📦 СКЛАД 2.0 ТА СПЕЦИФІКАЦІЇ (WMS) З ZOD ВАЛІДАЦІЄЮ ---

    getMaterials: async (adminCode: string): Promise<Material[]> => {
        // Бекенд віддає голий масив: [ { id: 1, name: '...', ... } ]
        const rawData = await api.get<unknown>('/api/v1/director/materials', getHeaders(adminCode));
        return z.array(MaterialSchema).parse(rawData); // 🛡️ Zod перевірить кожен об'єкт
    },

    createMaterial: (adminCode: string, name: string, unit: string, initialStock: number) =>
        api.post('/api/v1/director/materials', { name, unit, initial_stock: initialStock }, getHeaders(adminCode)),

    addTransaction: (adminCode: string, materialId: number, amount: number, type: 'IN' | 'OUT', comment: string, targetForemanId?: number) =>
        api.post('/api/v1/director/transaction', { material_id: materialId, amount, tx_type: type, comment, target_foreman_id: targetForemanId }, getHeaders(adminCode)),

    getSpecs: async (adminCode: string): Promise<BatterySpec[]> => {
        // Бекенд віддає обгортку: { status: 'success', data: [...] }
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/specs', getHeaders(adminCode));
        return z.array(BatterySpecSchema).parse(res.data); // 🛡️ Zod перевірить кожен об'єкт
    },

    addSpec: (adminCode: string, batteryName: string, materialId: number, quantity: number) =>
        api.post('/api/v1/director/specs', { battery_name: batteryName, material_id: materialId, quantity_per_unit: quantity }, getHeaders(adminCode)),
};