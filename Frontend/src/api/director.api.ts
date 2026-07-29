import { api } from './client.ts';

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
    worker_name: string; specialization: string; marks: LiveAttendanceMark[]; has_conflict: boolean;
}

export interface DirectorAttendanceUpdate {
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason: string | null;
}

export const directorApi = {
    getLiveShifts: (adminCode: string) => api.get<{ status: string; data: ShiftLiveStatus[] }>('/api/v1/director/shifts/live', { headers: { 'admin-code': adminCode } }),
    getAnalytics: (adminCode: string) => api.get<DirectorAnalytics & { status: string }>('/api/v1/director/analytics/prints', { headers: { 'admin-code': adminCode } }),
    getLiveAttendance: (adminCode: string, dateStr: string) => api.get<{ status: string; is_empty: boolean; data: LiveAttendanceRow[] }>(`/api/v1/director/shifts/live-attendance?date=${dateStr}`, { headers: { 'admin-code': adminCode } }),
    getPhasesAnalytics: (adminCode: string) => api.get<{ status: string; data: { name: string; Кількість: number }[] }>('/api/v1/director/analytics/phases', { headers: { 'admin-code': adminCode } }),
    // 🔥 СУПЕР-БЛОК: СКЛАД ТА СПЕЦИФІКАЦІЇ (WMS)
    getMaterials: (adminCode: string) =>
        api.get<any[]>('/api/v1/director/materials', { headers: { 'admin-code': adminCode } }),

    createMaterial: (adminCode: string, name: string, unit: string, initialStock: number) =>
        api.post('/api/v1/director/materials', { name, unit, initial_stock: initialStock }, { headers: { 'admin-code': adminCode } }),

    addTransaction: (adminCode: string, materialId: number, amount: number, type: 'IN' | 'OUT', comment: string) =>
        api.post('/api/v1/director/transaction', { material_id: materialId, amount, tx_type: type, comment }, { headers: { 'admin-code': adminCode } }),

    getSpecs: (adminCode: string) =>
        api.get<any[]>('/api/v1/director/specs', { headers: { 'admin-code': adminCode } }),

    addSpec: (adminCode: string, batteryName: string, materialId: number, quantity: number) =>
        api.post('/api/v1/director/specs', { battery_name: batteryName, material_id: materialId, quantity_per_unit: quantity }, { headers: { 'admin-code': adminCode } }),

    overrideAttendance: (adminCode: string, attId: number, data: DirectorAttendanceUpdate) =>
        api.put<{status: string, message: string}>(`/api/v1/director/attendance/${attId}/override`, data, { headers: { 'admin-code': adminCode } }),
};