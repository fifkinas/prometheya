import { z } from 'zod';

import { api } from '@/api/client';
import { validateList } from '@/api/validate';

/**
 * Staff roster and admin-side reports.
 *
 * `/admin/leaderboard` is the single busiest endpoint on the frontend — the
 * mobile admin panel, the director dashboard, the warehouse screen and the
 * warehouse tab each called it with their own hand-written `fetch`, their own
 * error handling, and (in two cases) their own copy of the same
 * "keep only the foremen" filter.
 */

export const StaffMemberSchema = z.object({
    id: z.number(),
    unique_code: z.string(),
    full_name: z.string(),
    // The backend sends "" rather than null for an unassigned post.
    specialization: z.string(),
    system_role: z.string(),
    is_hidden: z.boolean(),
    is_elite: z.boolean().optional(),
    hourly_rate: z.number(),
    rate_solder: z.number(),
    rate_weld: z.number(),
    rate_assemble: z.number(),
    today_total: z.number(),
});
export type StaffMember = z.infer<typeof StaffMemberSchema>;

/** Roles that may be handed material from the warehouse. */
const FOREMAN_ROLES = new Set(['sub_admin', 'shift_supervisor']);

/**
 * The full profile payload.
 *
 * `is_hidden` is required rather than optional on purpose. The backend field
 * defaults to `false`, so a partial payload does not mean "leave it alone" —
 * it means "unhide". The mobile admin panel omitted it, so a super admin who
 * corrected a rate for someone in the stealth roster silently pulled them back
 * into every foreman's worker list.
 */
export interface WorkerProfileUpdate {
    specialization: string;
    hourly_rate: number;
    rate_solder: number;
    rate_weld: number;
    rate_assemble: number;
    is_hidden: boolean;
    unique_code?: string;
}

export const adminApi = {
    getStaff: async (): Promise<StaffMember[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/admin/leaderboard');
        return validateList(StaffMemberSchema, res.data ?? [], 'admin/leaderboard');
    },

    updateWorkerProfile: (workerId: number, payload: WorkerProfileUpdate) =>
        api.put<{ status: string }>(`/api/v1/admin/worker/${workerId}/specialization`, payload),

    /** Grants or revokes the per-person Control Panel access («елітний бригадир»). */
    setWorkerElite: (workerId: number, isElite: boolean) =>
        api.put<{ status: string }>(`/api/v1/admin/worker/${workerId}/elite`, {
            is_elite: isElite,
        }),

    exportDailyShift: (targetDate: string) =>
        api.download('/api/v1/admin/export/daily_shift', `Звіт_виробництва_${targetDate}.xlsx`, {
            params: { target_date: targetDate },
        }),
};

/** Shared by the warehouse screen and the director's warehouse tab. */
export const selectForemen = (staff: StaffMember[]): StaffMember[] =>
    staff.filter((w) => FOREMAN_ROLES.has(w.system_role));
