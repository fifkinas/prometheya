import { z } from 'zod';

import { api } from '@/api/client';
import { PayDaySchema, WorkerRequestSchema } from '@/api/payments.schema';
import { validate, validateList } from '@/api/validate';

// The two rows the worker's phone reads as well. Defined in their own module
// and re-exported here so the existing imports keep working — see that file
// for why the cabinet may not import this one.
export { PayDaySchema, WorkerRequestSchema };
export type { PayDay, WorkerRequest } from '@/api/payments.schema';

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

/** One «підпис: значення» line of the big label, in the order it prints. */
export const BatteryLabelLineSchema = z.object({
    label: z.string(),
    value: z.string(),
});
export type BatteryLabelLine = z.infer<typeof BatteryLabelLineSchema>;

export const BatteryConfigSchema = z.object({
    id: z.number(),
    name: z.string(),
    norm: z.number(),
    // The number alone. Until 04.09.2026 it was the whole phrase, and two cards
    // filled in «1,95 кг» printed «Вага: 1,95 кг кг» -- the sticker appends the
    // unit itself.
    weight: z.string().nullable(),
    weight_unit: z.string().nullable(),
    is_active: z.boolean(),
    // null means nobody has said yet, which is not the same as zero: the box
    // form asks rather than dividing an order into infinitely many boxes.
    units_per_box: z.number().nullable(),
    label_lines: z.array(BatteryLabelLineSchema),
});
export type BatteryConfig = z.infer<typeof BatteryConfigSchema>;

/**
 * One line of the shop-floor sound self-check.
 *
 * `name` is a code, not a sentence: the Ukrainian lives on the server, where
 * the runbook reference belongs with the check that failed, and a test on
 * either side asserts the code.
 */
export const AudioCheckSchema = z.object({
    name: z.enum(['sink', 'decoder', 'player', 'speech']),
    ok: z.boolean(),
    detail: z.string(),
});
export type AudioCheck = z.infer<typeof AudioCheckSchema>;

export const ActionLogSchema = z.object({
    id: z.number(),
    admin: z.string(),
    action: z.string(),
    desc: z.string(),
    /** «21.08 14:31» — what the row shows. */
    time: z.string(),
    /**
     * The same instant in ISO, which is what makes the journal searchable by
     * year and by day. Nullable because a row written before the timestamp
     * default existed has none, and optional so a server that has not been
     * redeployed yet still validates.
     */
    at: z.string().nullable().optional(),
});
export type ActionLog = z.infer<typeof ActionLogSchema>;

/**
 * One payroll workbook that was actually generated, and what it was priced with.
 *
 * The two rates are typed into the modal below and remembered in THIS browser,
 * and the high-rate set is whatever «Довідник посад» says at the moment the
 * button is pressed — so two copies of the same period could differ and
 * neither said why (audit 26.08.2026, H-2). The server records every run now,
 * and the modal shows the last few of them.
 */
export const SalaryRunSchema = z.object({
    id: z.number(),
    period_start: z.string(),
    period_end: z.string(),
    generated_at: z.string(),
    /** The name as it was then: the person may since have left. */
    generated_by: z.string().nullable(),
    rate_high: z.number(),
    rate_low: z.number(),
    /** Post CODES, as the dictionary held them — labels can be renamed. */
    high_rate_codes: z.array(z.string()),
    row_count: z.number(),
    total_hours: z.number(),
    total_salary: z.number(),
});
export type SalaryRun = z.infer<typeof SalaryRunSchema>;

/**
 * What an hour costs at this plant, high post and ordinary post.
 *
 * One row on the server since batch «Д6». Before that the pair lived in
 * `localStorage` under `director_rate_high`/`director_rate_low`, which meant
 * the office computer and the laptop could price the same month differently
 * and neither of them was wrong about anything except being alone.
 */
export const PayrollRatesSchema = z.object({
    rate_high: z.number(),
    rate_low: z.number(),
    updated_at: z.string().nullable(),
});
export type PayrollRates = z.infer<typeof PayrollRatesSchema>;

/**
 * Which days the merged reports are allowed onto Google Drive, and whether
 * today has been skipped.
 *
 * `skip_upload_date` is the date itself rather than a flag, and `today` travels
 * beside it so the panel can say «сьогодні пропущено» without asking the
 * browser's clock — the plant runs on Kyiv time and a laptop may not.
 */
export const ExportUploadSettingsSchema = z.object({
    days: z.object({
        upload_mon: z.boolean(),
        upload_tue: z.boolean(),
        upload_wed: z.boolean(),
        upload_thu: z.boolean(),
        upload_fri: z.boolean(),
        upload_sat: z.boolean(),
        upload_sun: z.boolean(),
    }),
    skip_upload_date: z.string().nullable(),
    today: z.string(),
});
export type ExportUploadSettings = z.infer<typeof ExportUploadSettingsSchema>;
export type UploadDay = keyof ExportUploadSettings['days'];

/**
 * The rates a payment is offered at, and where they came from.
 *
 * A suggestion, not a setting: they are read off the last payroll run so the
 * cash and the sheet are the same money, and the person paying confirms them
 * before anything is written. When the plant has never run payroll, the pair
 * is the shared setting above and `source` says so.
 */
export const PayRatesSchema = z.object({
    rate_high: z.number(),
    rate_low: z.number(),
    source: z.string().nullable(),
});
export type PayRates = z.infer<typeof PayRatesSchema>;

export const WorkerPaymentsSchema = z.object({
    worker: z.object({
        id: z.number(),
        full_name: z.string(),
        specialization: z.string().nullable(),
        is_archived: z.boolean(),
    }),
    month: z.string(),
    rates: PayRatesSchema,
    /** The days of the month on screen — worked days only, absences are not days. */
    days: z.array(PayDaySchema),
    /**
     * Days the month settled as «не був», with the reason CODE — the label
     * dictionary is ABSENCE_REASONS on this side. Month-bounded, unlike the
     * debt: an absence owes nothing and only explains a gap that is on screen.
     */
    absences: z.array(z.object({ date: z.string(), reason: z.string() })),
    /** Every unpaid day ever, oldest first. What «Оплатити зараз» offers. */
    unpaid: z.array(PayDaySchema),
    debt: z.object({
        days: z.number(),
        hours: z.number(),
        amount: z.number(),
        oldest: z.string().nullable(),
    }),
});
export type WorkerPayments = z.infer<typeof WorkerPaymentsSchema>;

export const PaymentsRowSchema = z.object({
    worker_id: z.number(),
    full_name: z.string(),
    specialization: z.string().nullable(),
    is_archived: z.boolean(),
    /** Keyed by day-of-month as a string; a missing key means «не працював». */
    cells: z.record(
        z.string(),
        z.object({ hours: z.number(), amount: z.number(), paid: z.boolean() }),
    ),
    month_hours: z.number(),
    month_amount: z.number(),
    /** NOT bounded by the month on screen — see the panel's own note. */
    debt_days: z.number(),
    debt_amount: z.number(),
});
export type PaymentsRow = z.infer<typeof PaymentsRowSchema>;

export const PaymentsMonthSchema = z.object({
    month: z.string(),
    days_in_month: z.number(),
    rates: PayRatesSchema,
    people: z.array(PaymentsRowSchema),
    totals: z.object({
        debt_days: z.number(),
        debt_amount: z.number(),
        month_amount: z.number(),
    }),
});
export type PaymentsMonth = z.infer<typeof PaymentsMonthSchema>;

/**
 * The office worklist: everything the shop floor has asked for.
 *
 * Two lists rather than one flagged one, because they are read in opposite
 * orders — the open ones oldest first (whoever has waited longest is on top),
 * the answered ones newest first: the tail somebody scrolls to check
 * «а що з учорашнім?».
 */
export const WorkerRequestsBoardSchema = z.object({
    open: z.array(WorkerRequestSchema),
    closed: z.array(WorkerRequestSchema),
});
export type WorkerRequestsBoard = z.infer<typeof WorkerRequestsBoardSchema>;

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

export const DayExportRevisionSchema = z.object({
    // 1 is the ordinary evening export; 2 and up are corrections.
    revision: z.number(),
    file_name: z.string().nullable(),
    drive_link: z.string().nullable(),
    worklog_file_name: z.string().nullable(),
    worklog_link: z.string().nullable(),
    // Absent on rows the migration backfilled for days exported before this
    // history existed — those know their number and nothing else.
    created_at: z.string().nullable(),
});
export type DayExportRevision = z.infer<typeof DayExportRevisionSchema>;

export const DayExportStateSchema = z.object({
    work_date: z.string(),
    is_exported: z.boolean(),
    /** Pulled back for a correction and not yet re-uploaded. */
    is_reopened: z.boolean(),
    closed_shifts: z.number(),
    last_revision: z.number().nullable(),
    next_revision: z.number(),
    exports: z.array(DayExportRevisionSchema),
});
export type DayExportState = z.infer<typeof DayExportStateSchema>;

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
    // The foreman's note on the mark — shown in the dossier and roster tooltip.
    comment: z.string().nullable().optional(),
    submitted_at: z.number().optional(),
    // When THIS person was decided about, ISO with the Kyiv offset. Distinct
    // from `submitted_at`, which is when the whole statement was handed in —
    // one value shared by every row in it, and absent while it is a draft.
    // Nullable: rows that predate the column have no honest time, and the
    // calendar then names the marker without an hour.
    marked_at: z.string().nullable().optional(),
    // Written by the foreman submitting his own shift, not by a person marking
    // him — any manual mark outranks it in the payroll merge.
    is_auto: z.boolean().optional(),
    // From a shift still in draft: not submitted yet, badged «Попередньо».
    is_preliminary: z.boolean().optional(),
    // Set by «Перезаписати явку в усіх бригадирів»: the tablet may no longer
    // overwrite this mark, and the merge takes it instead of the smallest
    // figure. Formatted Kyiv time, or null for an ordinary mark.
    locked_at: z.string().nullable().optional(),
    locked_by_id: z.number().nullable().optional(),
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
    // The director has settled this day: the merge stops looking for the
    // smallest figure and takes his. Optional so an older backend, or a
    // fixture written before batch 12, still parses.
    is_locked: z.boolean().optional(),
});
export type LiveAttendanceRow = z.infer<typeof LiveAttendanceRowSchema>;

export const PhasePointSchema = z.object({
    name: z.string(),
    Кількість: z.number(),
});
export type PhasePoint = z.infer<typeof PhasePointSchema>;

/**
 * One person's output for a day — «хто скільки зробив».
 *
 * `good` is already net of scrap and `defect_rate` is a share of everything
 * built, both computed by core/output.py on the server. The panel does no
 * arithmetic of its own on purpose: every screen that summed these rows its own
 * way is how a doubled total stayed invisible for months.
 */
export const WorkerOutputRowSchema = z.object({
    // null for a worker deleted mid-day, whose output the report still keeps.
    worker_id: z.number().nullable(),
    full_name: z.string(),
    specialization: z.string(),
    good: z.number(),
    defect: z.number(),
    defect_rate: z.number(),
});
export type WorkerOutputRow = z.infer<typeof WorkerOutputRowSchema>;

const QualityBucketSchema = z.object({
    good: z.number(),
    defect: z.number(),
    defect_rate: z.number(),
});

export const QualityAnalyticsSchema = z.object({
    period: z.object({ from: z.string(), to: z.string() }),
    totals: QualityBucketSchema,
    by_worker: z.array(QualityBucketSchema.extend({ full_name: z.string() })),
    by_battery: z.array(QualityBucketSchema.extend({ battery_name: z.string() })),
    by_reason: z.array(QualityBucketSchema.extend({ reason: z.string() })),
    by_stage: z.array(QualityBucketSchema.extend({ stage: z.string() })),
});
export type QualityAnalytics = z.infer<typeof QualityAnalyticsSchema>;

/** One editable scrap reason, as the director's dictionary view sends it. */
export const DefectReasonRowSchema = z.object({
    id: z.number(),
    code: z.string(),
    is_retired: z.boolean(),
});
export type DefectReasonRow = z.infer<typeof DefectReasonRowSchema>;

export interface DirectorAttendanceUpdate {
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason: string | null;
}

/** One row of the dossier's «Історія змін явки» — who rewrote whose day. */
export const AttendanceHistoryEntrySchema = z.object({
    id: z.number(),
    work_date: z.string(),
    actor_name: z.string(),
    action: z.string(),
    // Ready-to-render Ukrainian summary composed by the backend at write time.
    details: z.string(),
    created_at: z.string().nullable(),
});
export type AttendanceHistoryEntry = z.infer<typeof AttendanceHistoryEntrySchema>;

export const WeightUnitSchema = z.object({
    id: z.number(),
    code: z.string(),
});
export type WeightUnit = z.infer<typeof WeightUnitSchema>;

export interface BatteryConfigPayload {
    name: string;
    norm: number;
    // Digits and at most one separator. The server refuses anything else rather
    // than tidying it, so what is sent here is what the sticker will say.
    weight: string | null;
    weight_unit: string | null;
    is_active: boolean;
    units_per_box: number | null;
    // The whole list every time: the server replaces it wholesale, so a line
    // left out here is a line deleted.
    label_lines: BatteryLabelLine[];
}

// ==========================================
// DIRECTOR API CLIENT
// ==========================================

export const directorApi = {
    // --- ANALYTICS AND DASHBOARDS ---
    // No adminCode in the parameters: the server identifies the user by the HttpOnly cookie.

    /**
     * «Статуси бригадирів» for one day. No date means today — what the /tv
     * screen keeps asking; the panel passes the picker's date so
     * «хто здав і коли» follows it instead of the wall clock.
     */
    getLiveShifts: async (dateStr?: string): Promise<ShiftLiveStatus[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/shifts/live',
            dateStr ? { params: { date: dateStr } } : undefined,
        );
        return validateList(ShiftLiveStatusSchema, res.data ?? [], 'director/shifts/live');
    },

    getAnalytics: async (): Promise<DirectorAnalytics> => {
        const res = await api.get<unknown>('/api/v1/director/analytics/prints');
        return validate(DirectorAnalyticsSchema, res, 'director/analytics/prints');
    },

    /**
     * The attendance board for one day.
     *
     * `includeDrafts` is «Показати чернетки» and nothing else. A foreman's marks
     * belong to him until he presses «Зберегти зміну»; the server sends
     * submitted statements only unless this asks otherwise, and what comes back
     * under it is flagged `is_preliminary`.
     */
    getLiveAttendance: async (
        dateStr: string,
        includeDrafts = false,
    ): Promise<LiveAttendanceRow[]> => {
        const res = await api.get<{ status: string; is_empty: boolean; data: unknown }>(
            '/api/v1/director/shifts/live-attendance',
            { params: { date: dateStr, drafts: includeDrafts } },
        );
        return validateList(LiveAttendanceRowSchema, res.data ?? [], 'director/live-attendance');
    },

    getPhasesAnalytics: async (): Promise<PhasePoint[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/analytics/phases',
        );
        return validateList(PhasePointSchema, res.data ?? [], 'director/analytics/phases');
    },

    /** Who made how much on `dateStr`; today when omitted. */
    getWorkerOutput: async (dateStr?: string): Promise<WorkerOutputRow[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/analytics/output',
            dateStr ? { params: { target_date: dateStr } } : undefined,
        );
        return validateList(WorkerOutputRowSchema, res.data ?? [], 'director/analytics/output');
    },

    /** Scrap over a period, by person, item, cause and stage. */
    getQualityAnalytics: async (startDate: string, endDate: string): Promise<QualityAnalytics> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/analytics/quality',
            { params: { start_date: startDate, end_date: endDate } },
        );
        return validate(QualityAnalyticsSchema, res.data, 'director/analytics/quality');
    },

    getDefectReasons: async (includeRetired = false): Promise<DefectReasonRow[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/quality/reasons',
            { params: { include_retired: includeRetired } },
        );
        return validateList(DefectReasonRowSchema, res.data ?? [], 'director/quality/reasons');
    },

    createDefectReason: (name: string) =>
        api.post<{ status: string }>('/api/v1/director/quality/reasons', { name }),

    setDefectReasonRetired: (reasonId: number, isRetired: boolean) =>
        api.put<{ status: string }>(`/api/v1/director/quality/reasons/${reasonId}`, {
            is_retired: isRetired,
        }),

    /**
     * Drop a reason out of the dictionary for good.
     *
     * Defects already filed are untouched: `work_logs.defect_reason` holds the
     * text that was chosen, not a reference to this row — same arrangement as
     * a battery's name, and the same reason deleting is safe. `work_logs` in
     * the answer counts the records that keep naming it.
     */
    deleteDefectReason: (reasonId: number) =>
        api.delete<{
            status: string;
            data: { id: number; code: string; work_logs: number };
        }>(`/api/v1/director/quality/reasons/${reasonId}`),

    /**
     * «Перезаписати явку в усіх бригадирів»: the director's mark lands in
     * every shift of the date, existing row or not. The old single-mark
     * override left the other foremen's marks standing, and the payroll
     * merge re-opened the argument the director had already settled.
     */
    overrideDayAttendance: (workerId: number, targetDate: string, data: DirectorAttendanceUpdate) =>
        api.put<{ status: string; message: string }>('/api/v1/director/attendance/override-day', {
            worker_id: workerId,
            target_date: targetDate,
            ...data,
        }),

    /** The dossier's «Історія змін явки», newest first. */
    getAttendanceHistory: async (workerId: number): Promise<AttendanceHistoryEntry[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/director/worker/${workerId}/attendance-history`,
        );
        return validateList(
            AttendanceHistoryEntrySchema,
            res.data ?? [],
            'director/attendance-history',
        );
    },

    /**
     * «Скинути явку» for one person on a date: every mark dies and a tombstone
     * keeps the panels' auto-inserts from resurrecting it. The worker shows
     * as unmarked in every foreman's panel until someone marks them again.
     */
    resetWorkerAttendance: (workerId: number, targetDate: string) =>
        api.post<{ status: string; message: string }>('/api/v1/director/attendance/reset', {
            worker_id: workerId,
            target_date: targetDate,
        }),

    /** «Скинути явку всім» for a date — MANAGE_SYSTEM only, the server enforces it. */
    resetDayAttendance: (targetDate: string) =>
        api.post<{ status: string; message: string }>('/api/v1/director/attendance/reset-day', {
            target_date: targetDate,
        }),

    /**
     * «Відкликати» a foreman's submitted shift: closed → draft. Supervisor
     * roles may recall any shift; the endpoint lives on the foreman router
     * because it is the same operation the tablet performs on its own shift.
     */
    reopenShift: (shiftId: number) =>
        api.post<{ status: string; detail?: string }>(`/api/v1/foreman/shift/${shiftId}/reopen`),

    /**
     * «Здати за бригадира»: draft → closed for somebody else's shift. Same
     * endpoint the tablet submits with — assert_can_edit_shift lets a
     * supervisor through for any shift, and the server records who submitted
     * for whom and tells the foreman in Telegram.
     */
    closeShift: (shiftId: number) =>
        api.post<{ status: string; detail?: string }>(`/api/v1/foreman/shift/${shiftId}/close`),

    /**
     * `message` names the channel it actually went out on: «надіслано в Telegram»
     * or «відтворено в цеху». Two different things happen behind one endpoint,
     * and the toast should say which of them did.
     */
    broadcast: (text: string, target: 'telegram' | 'audio') =>
        api.post<{ status: string; message: string }>('/api/v1/director/broadcast', {
            text,
            target,
        }),

    getAudioStatus: async (): Promise<AudioCheck[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/audio-status',
        );
        return validateList(AudioCheckSchema, res.data ?? [], 'director/audio-status');
    },

    /**
     * Say one phrase in the shop and report what actually happened.
     *
     * Answers 200 with `status: 'error'` on a failure rather than throwing:
     * the message is the product here, and the caller is a diagnostics panel,
     * not somebody trying to make an announcement.
     */
    testAudio: () => api.post<{ status: string; message: string }>('/api/v1/director/audio-test'),

    getActionLogs: async (): Promise<ActionLog[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/action-logs',
        );
        return validateList(ActionLogSchema, res.data ?? [], 'director/action-logs');
    },

    /**
     * Remove one line from the journal — «Програміст» only (`delete_action_logs`).
     *
     * It does not make the line disappear: the server replaces it with a record
     * saying a line was deleted, by whom, and what kind it was. That is the
     * whole reason this exists as a single-row operation and not a filter —
     * the journal stays a journal, and the one entry that should never have
     * been written can still go.
     */
    deleteActionLog: (entryId: number) =>
        api.delete<{ status: string; deleted_id: number }>(
            `/api/v1/director/action-logs/${entryId}`,
        ),

    /** The last payroll runs — «за якими ставками ми платили минулого разу». */
    getSalaryRuns: async (): Promise<SalaryRun[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/salary/runs',
        );
        return validateList(SalaryRunSchema, res.data ?? [], 'director/salary/runs');
    },

    /**
     * The workbook. No rates travel with the request since batch «Д6»: they
     * used to come out of this browser's localStorage, so the same period
     * priced differently depending on which computer pressed the button.
     */
    exportSalary: (startDate: string, endDate: string) =>
        api.download('/api/v1/director/export/salary', `Зарплата_${startDate}_${endDate}.xlsx`, {
            params: { start_date: startDate, end_date: endDate },
        }),

    /** What an hour costs, shared by the whole office. */
    getPayrollRates: async (): Promise<PayrollRates> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/payroll-rates',
        );
        return validate(PayrollRatesSchema, res.data, 'director/payroll-rates');
    },

    savePayrollRates: (rateHigh: number, rateLow: number) =>
        api.put<{ status: string; rate_high: number; rate_low: number; changed: boolean }>(
            '/api/v1/director/payroll-rates',
            { rate_high: rateHigh, rate_low: rateLow },
        ),

    /** Which weekdays upload to Drive, and whether today is being skipped. */
    getExportSettings: async (): Promise<ExportUploadSettings> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/export-settings',
        );
        return validate(ExportUploadSettingsSchema, res.data, 'director/export-settings');
    },

    /**
     * Change one switch, or the skip, or both. Whatever is omitted is left
     * alone — the panel saves one control at a time, so a browser that has been
     * open all afternoon cannot undo somebody else's change on its way past.
     */
    saveExportSettings: async (patch: {
        days?: Partial<Record<UploadDay, boolean>>;
        skip_today?: boolean;
    }): Promise<ExportUploadSettings> => {
        const res = await api.put<{ status: string; data: unknown }>(
            '/api/v1/director/export-settings',
            patch,
        );
        return validate(ExportUploadSettingsSchema, res.data, 'director/export-settings PUT');
    },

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

    /**
     * What has already gone to Drive for a date, and whether the day is frozen
     * or waiting for a correction. Until this existed the only record of a
     * day's files was a Telegram message.
     */
    getDayExportState: async (dateStr: string): Promise<DayExportState> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/director/timesheet/${dateStr}/exports`,
        );
        return validate(DayExportStateSchema, res.data, 'director/timesheet-exports');
    },

    /**
     * Unfreeze an exported day so the timesheet can be corrected. MANAGE_SYSTEM
     * only, and the reason goes into the action log verbatim — the figures have
     * already been paid from.
     */
    reopenExportedDay: (dateStr: string, reason: string) =>
        api.post<{ status: string; message: string }>(
            `/api/v1/director/timesheet/${dateStr}/reopen`,
            { reason },
        ),

    // --- BATTERY CATALOGUE ---

    getBatteries: async (): Promise<BatteryConfig[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/batteries');
        return validateList(BatteryConfigSchema, res.data ?? [], 'director/batteries');
    },

    /** The units a weight may be given in, for the selector beside the number. */
    getWeightUnits: async (): Promise<WeightUnit[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/weight-units',
        );
        return validateList(WeightUnitSchema, res.data ?? [], 'director/weight-units');
    },

    /** Add one from inside the battery card, without leaving it. */
    createWeightUnit: (code: string) =>
        api.post<{ status: string; data: { id: number; code: string } }>(
            '/api/v1/director/weight-units',
            { code },
        ),

    createBattery: (payload: BatteryConfigPayload) =>
        api.post<{ status: string }>('/api/v1/director/batteries', payload),

    updateBattery: (batteryId: number, payload: BatteryConfigPayload) =>
        api.put<{ status: string }>(`/api/v1/director/batteries/${batteryId}`, payload),

    /**
     * Remove a card, its label lines and its warehouse specification.
     *
     * Output already recorded is untouched: shifts store the battery's NAME,
     * not a reference to this row, so payroll for past shifts is unaffected.
     * The «Архів» switch is the other half of the owner's choice — it hides
     * the model from foremen and keeps everything.
     */
    deleteBattery: (batteryId: number) =>
        api.delete<{
            status: string;
            data: { name: string; label_lines: number; specs: number };
        }>(`/api/v1/director/batteries/${batteryId}`),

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

    // --- PAYMENTS ---

    getPaymentsMonth: async (month: string): Promise<PaymentsMonth> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/director/payments?month=${month}`,
        );
        return validate(PaymentsMonthSchema, res.data, 'director/payments');
    },

    getWorkerPayments: async (workerId: number, month: string): Promise<WorkerPayments> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/director/payments/worker/${workerId}?month=${month}`,
        );
        return validate(WorkerPaymentsSchema, res.data, 'director/payments/worker');
    },

    /**
     * Settle the named days.
     *
     * Dates and the two rates the modal showed, and nothing else — no amounts.
     * The server prices every day again from the attendance, so a screen
     * cannot name its own price.
     */
    payWorkerDays: (
        workerId: number,
        workDates: string[],
        rateHigh: number,
        rateLow: number,
        comment?: string,
    ) =>
        api.post<{
            status: string;
            payout_id: number;
            days: number;
            total_amount: number;
            period: string;
        }>(`/api/v1/director/payments/worker/${workerId}`, {
            work_dates: workDates,
            rate_high: rateHigh,
            rate_low: rateLow,
            ...(comment ? { comment } : {}),
        }),

    /**
     * Cancel one receipt whole; its days go back into the debt. The only
     * undo payments have — there is no per-day un-pay, a wrong receipt is
     * cancelled and the right days are paid again.
     */
    voidPayout: (payoutId: number) =>
        api.delete<{ status: string; days: number; total_amount: number }>(
            `/api/v1/director/payments/payout/${payoutId}`,
        ),

    // --- WHAT THE SHOP FLOOR ASKED FOR ---

    getWorkerRequests: async (): Promise<WorkerRequestsBoard> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/worker-requests',
        );
        return validate(WorkerRequestsBoardSchema, res.data, 'director/worker-requests');
    },

    /**
     * Answer one ask: «Виконано», or «Відхилити» with the reason in words.
     *
     * The comment is optional on the wire and mandatory for a decline — the
     * server refuses one without it, because «відхилено» alone on a phone
     * screen is exactly the notebook this table replaced. Answering moves no
     * money: the payout still happens on this same tab.
     */
    answerWorkerRequest: (requestId: number, action: 'resolve' | 'decline', comment?: string) =>
        api.put<{ status: string; request: unknown }>(
            `/api/v1/director/worker-requests/${requestId}`,
            { action, ...(comment ? { comment } : {}) },
        ),
};
