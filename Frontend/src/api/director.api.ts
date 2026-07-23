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
    global_trends: {
        today: number;
        last_3_days: number;
        last_7_days: number;
    };
    worker_totals: Record<string, { total: number; roles: Record<string, number> }>;
    print_matrix: PrintMatrixItem[];
}

export interface LiveAttendanceMark {
    foreman: string;
    is_present: boolean;
    hours: number;
    minutes: number;
}
export interface LiveAttendanceRow {
    worker_name: string;
    specialization: string;
    marks: LiveAttendanceMark[];
    has_conflict: boolean;
}

// 🔥 ДОДАНО: Тепер кожна функція приймає adminCode і передає його в headers
export const directorApi = {
    getLiveShifts: (adminCode: string) => api.get<{ status: string; data: ShiftLiveStatus[] }>('/api/v1/director/shifts/live', { headers: { 'admin-code': adminCode } }),
    getAnalytics: (adminCode: string) => api.get<DirectorAnalytics & { status: string }>('/api/v1/director/analytics/prints', { headers: { 'admin-code': adminCode } }),
    getLiveAttendance: (adminCode: string) => api.get<{ status: string; is_empty: boolean; data: LiveAttendanceRow[] }>('/api/v1/director/shifts/live-attendance', { headers: { 'admin-code': adminCode } }),
};