import { z } from 'zod';

import { api } from '@/api/client';
import { validateList } from '@/api/validate';

/**
 * The two routes the shop-floor TV may read without a session.
 *
 * They deliberately expose less than their authenticated counterparts: a name
 * and a counter, no payroll numbers and no pay rates. The TV used to call
 * `/admin/leaderboard` with a hardcoded `admin-code` baked into the bundle,
 * which handed full API access to anyone who opened DevTools on that screen.
 */

export const PublicLeaderboardRowSchema = z.object({
    full_name: z.string(),
    today_total: z.number(),
});
export type PublicLeaderboardRow = z.infer<typeof PublicLeaderboardRowSchema>;

/**
 * Note the absence of `foreman_id`. The public route strips it on purpose, and
 * the TV screen keyed its shift rows on `shift.foreman_id` anyway — an
 * undefined key on every row.
 */
export const PublicShiftRowSchema = z.object({
    foreman_name: z.string(),
    status: z.string(),
    submitted_at: z.string(),
});
export type PublicShiftRow = z.infer<typeof PublicShiftRowSchema>;

export const publicApi = {
    getLeaderboard: async (): Promise<PublicLeaderboardRow[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/public/leaderboard');
        return validateList(PublicLeaderboardRowSchema, res.data ?? [], 'public/leaderboard');
    },

    getLiveShifts: async (): Promise<PublicShiftRow[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/public/shifts/live');
        return validateList(PublicShiftRowSchema, res.data ?? [], 'public/shifts/live');
    },
};
