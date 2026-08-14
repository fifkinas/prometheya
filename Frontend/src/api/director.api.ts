import { z } from 'zod';

import { api } from '@/api/client';
import { validate, validateList } from '@/api/validate';

// ==========================================
// ZOD SCHEMAS
// ==========================================
// Everything the director's dashboard renders used to be typed `any[]`, so a
// renamed backend field showed up as a blank cell rather than an error. The
// schemas below give the components real types and report drift at runtime —
// see api/validate.ts for why they report instead of throwing.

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

export const BatteryConfigSchema = z.object({
    id: z.number(),
    name: z.string(),
    norm: z.number(),
    weight: z.string().nullable(),
    is_active: z.boolean(),
});
export type BatteryConfig = z.infer<typeof BatteryConfigSchema>;

export const ActionLogSchema = z.object({
    id: z.number(),
    admin: z.string(),
    action: z.string(),
    desc: z.string(),
    time: z.string(),
});
export type ActionLog = z.infer<typeof ActionLogSchema>;

export const ShiftLiveStatusSchema = z.object({
    foreman_id: z.number(),
    foreman_name: z.string(),
    shift_id: z.number().nullable(),
    status: z.enum(['not_started', 'draft', 'closed', 'exported']),
    submitted_at: z.string(),
    // HH:MM of the last tablet autosave, '-' when the panel was never touched.
    // Draft + activity renders as «Бригадир в процесі».
    last_activity: z.string().optional(),
});
export type ShiftLiveStatus = z.infer<typeof ShiftLiveStatusSchema>;

export const PrintMatrixItemSchema = z.object({
    author: z.string(),
    printed_for: z.array(z.object({ target: z.string(), amount: z.number() })),
    total_by_author: z.number(),
});
export type PrintMatrixItem = z.infer<typeof PrintMatrixItemSchema>;

export const DirectorAnalyticsSchema = z.object({
    global_trends: z.object({
        today: z.number(),
        last_3_days: z.number(),
        last_7_days: z.number(),
    }),
    worker_totals: z.record(
        z.string(),
        z.object({ total: z.number(), roles: z.record(z.string(), z.number()) }),
    ),
    print_matrix: z.array(PrintMatrixItemSchema),
});
export type DirectorAnalytics = z.infer<typeof DirectorAnalyticsSchema>;

export const LiveAttendanceMarkSchema = z.object({
    att_id: z.number(),
    foreman: z.string(),
    is_present: z.boolean(),
    hours: z.number(),
    minutes: z.number(),
    // Hours as they stand *right now* for a shift still in progress: the
    // backend caps the foreman's optimistic entry at the time actually elapsed.
    live_hours: z.number(),
    live_minutes: z.number(),
    absence_reason: z.string().nullable().optional(),
    submitted_at: z.number().optional(),
    // Written by the foreman submitting his own shift, not by a person marking
    // him — any manual mark outranks it in the payroll merge.
    is_auto: z.boolean().optional(),
    // From a shift still in draft: not submitted yet, badged «Попередньо».
    is_preliminary: z.boolean().optional(),
});
export type LiveAttendanceMark = z.infer<typeof LiveAttendanceMarkSchema>;

export const LiveAttendanceRowSchema = z.object({
    // The id is the join key to the staff roster — matching by full_name
    // collapsed two same-named workers into one card.
    worker_id: z.number(),
    worker_name: z.string(),
    specialization: z.string(),
    marks: z.array(LiveAttendanceMarkSchema),
    // True when two foremen marked the same person differently — the case the
    // 17:40 merge cannot resolve on its own.
    has_conflict: z.boolean(),
});
export type LiveAttendanceRow = z.infer<typeof LiveAttendanceRowSchema>;

export const PhasePointSchema = z.object({
    name: z.string(),
    Кількість: z.number(),
});
export type PhasePoint = z.infer<typeof PhasePointSchema>;

export interface DirectorAttendanceUpdate {
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason: string | null;
}

export interface BatteryConfigPayload {
    name: string;
    norm: number;
    weight: string | null;
    is_active: boolean;
}

// ==========================================
// DIRECTOR API CLIENT
// ==========================================

export const directorApi = {
    // --- ANALYTICS AND DASHBOARDS ---
    // No adminCode in the parameters: the server identifies the user by the HttpOnly cookie.

    getLiveShifts: async (): Promise<ShiftLiveStatus[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/shifts/live',
        );
        return validateList(ShiftLiveStatusSchema, res.data ?? [], 'director/shifts/live');
    },

    getAnalytics: async (): Promise<DirectorAnalytics> => {
        const res = await api.get<unknown>('/api/v1/director/analytics/prints');
        return validate(DirectorAnalyticsSchema, res, 'director/analytics/prints');
    },

    getLiveAttendance: async (dateStr: string): Promise<LiveAttendanceRow[]> => {
        const res = await api.get<{ status: string; is_empty: boolean; data: unknown }>(
            '/api/v1/director/shifts/live-attendance',
            { params: { date: dateStr } },
        );
        return validateList(LiveAttendanceRowSchema, res.data ?? [], 'director/live-attendance');
    },

    getPhasesAnalytics: async (): Promise<PhasePoint[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/analytics/phases',
        );
        return validateList(PhasePointSchema, res.data ?? [], 'director/analytics/phases');
    },

    overrideAttendance: (attId: number, data: DirectorAttendanceUpdate) =>
        api.put<{ status: string; message: string }>(
            `/api/v1/director/attendance/${attId}/override`,
            data,
        ),

    /**
     * «Відкликати» a foreman's submitted shift: closed → draft. Supervisor
     * roles may recall any shift; the endpoint lives on the foreman router
     * because it is the same operation the tablet performs on its own shift.
     */
    reopenShift: (shiftId: number) =>
        api.post<{ status: string; detail?: string }>(`/api/v1/foreman/shift/${shiftId}/reopen`),

    broadcast: (text: string, target: 'telegram' | 'audio') =>
        api.post<{ status: string }>('/api/v1/director/broadcast', { text, target }),

    getActionLogs: async (): Promise<ActionLog[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/action-logs',
        );
        return validateList(ActionLogSchema, res.data ?? [], 'director/action-logs');
    },

    exportSalary: (startDate: string, endDate: string, rateHigh: number, rateLow: number) =>
        api.download('/api/v1/director/export/salary', `Зарплата_${startDate}_${endDate}.xlsx`, {
            params: {
                start_date: startDate,
                end_date: endDate,
                rate_high: rateHigh,
                rate_low: rateLow,
            },
        }),

    // --- ON-DEMAND DAY MERGES (no Drive, no status change) ---
    // `final` merges submitted statements only; `preview` folds in drafts and
    // is labelled «проміжна» both in the filename and inside the workbook.

    downloadAttendanceMerge: (dateStr: string, mode: 'final' | 'preview') =>
        api.download(
            '/api/v1/director/export/attendance',
            `${mode === 'preview' ? 'Явка_проміжна' : 'Явка'}_${dateStr}.xlsx`,
            { params: { date: dateStr, mode } },
        ),

    downloadOutputMerge: (dateStr: string, mode: 'final' | 'preview') =>
        api.download(
            '/api/v1/director/export/output',
            `${mode === 'preview' ? 'Виробіток_проміжний' : 'Виробіток'}_${dateStr}.xlsx`,
            { params: { date: dateStr, mode } },
        ),

    /**
     * The evening merge on demand: flips closed → exported, uploads to Google
     * Drive, and the 17:40 job skips the date. Guarded by a multi-step
     * confirmation in ExportPanel — this is not a download, it changes state.
     */
    runDailyExport: (dateStr: string) =>
        api.post<{ status: string; message: string }>('/api/v1/director/export/run-daily', {
            target_date: dateStr,
        }),

    // --- BATTERY CATALOGUE ---

    getBatteries: async (): Promise<BatteryConfig[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/batteries');
        return validateList(BatteryConfigSchema, res.data ?? [], 'director/batteries');
    },

    createBattery: (payload: BatteryConfigPayload) =>
        api.post<{ status: string }>('/api/v1/director/batteries', payload),

    updateBattery: (batteryId: number, payload: BatteryConfigPayload) =>
        api.put<{ status: string }>(`/api/v1/director/batteries/${batteryId}`, payload),

    // --- WAREHOUSE 2.0 AND BILLS OF MATERIAL (WMS) ---

    getMaterials: async (): Promise<Material[]> => {
        const rawData = await api.get<unknown>('/api/v1/director/materials');
        return validateList(MaterialSchema, rawData, 'director/materials');
    },

    createMaterial: (name: string, unit: string, initialStock: number) =>
        api.post('/api/v1/director/materials', { name, unit, initial_stock: initialStock }),

    updateMaterial: (materialId: number, name: string, unit: string) =>
        api.put<{ status: string }>(`/api/v1/director/materials/${materialId}`, { name, unit }),

    addTransaction: (
        materialId: number,
        amount: number,
        type: 'IN' | 'OUT',
        comment: string,
        targetForemanId?: number,
    ) =>
        api.post('/api/v1/director/transaction', {
            material_id: materialId,
            amount,
            tx_type: type,
            comment,
            target_foreman_id: targetForemanId,
        }),

    getSpecs: async (): Promise<BatterySpec[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/specs');
        return validateList(BatterySpecSchema, res.data ?? [], 'director/specs');
    },

    addSpec: (batteryName: string, materialId: number, quantity: number) =>
        api.post('/api/v1/director/specs', {
            battery_name: batteryName,
            material_id: materialId,
            quantity_per_unit: quantity,
        }),
};
