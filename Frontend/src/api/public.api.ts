import { z } from 'zod';

import { api } from '@/api/client';
import { validate, validateList } from '@/api/validate';

/**
 * The routes the shop-floor TV may read without a session.
 *
 * They deliberately expose less than their authenticated counterparts: a name
 * and a counter, no payroll numbers and no pay rates. The TV used to call
 * `/admin/leaderboard` with a hardcoded `admin-code` baked into the bundle,
 * which handed full API access to anyone who opened DevTools on that screen.
 */

export const PublicLeaderboardRowSchema = z.object({
    full_name: z.string(),
    // Two counts of one day, and they are MEANT to differ: `today_total` is
    // labels printed (before the work), `today_output` is work the foreman
    // recorded (after it). The board draws both with their names on them —
    // owner decision, 22.08.2026. Neither is derivable from the other, so a
    // screen that shows one is always answering a question nobody asked.
    today_total: z.number(),
    today_output: z.number(),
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

/**
 * Today's quality, for the tile on the shop-floor screen.
 *
 * Three figures and no names: the board hangs where the whole plant reads it,
 * and «хто накосячив» on a wall is not a quality system.
 */
export const PublicQualitySchema = z.object({
    good: z.number(),
    defect: z.number(),
    defect_rate: z.number(),
});
export type PublicQuality = z.infer<typeof PublicQualitySchema>;

/**
 * Today's scanned production, for the wall display (batch «З»).
 *
 * Three counts and no names, for the same reason the quality tile has none:
 * who scanned what is the foreman's dashboard, behind a right, and never the
 * wall.
 *
 * A fourth tile counted minted labels under the word «Зібрано» and is gone
 * («П-0», 19.09.2026): printing a sticker is not assembling a pack, and the
 * wall the whole shop reads is the last place to blur the two.
 */
export const ProductionTodaySchema = z.object({
    welded: z.number().int(),
    soldered: z.number().int(),
    ready: z.number().int(),
});
export type ProductionToday = z.infer<typeof ProductionTodaySchema>;

export const publicApi = {
    getLeaderboard: async (): Promise<PublicLeaderboardRow[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/public/leaderboard');
        return validateList(PublicLeaderboardRowSchema, res.data ?? [], 'public/leaderboard');
    },

    getLiveShifts: async (): Promise<PublicShiftRow[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/public/shifts/live');
        return validateList(PublicShiftRowSchema, res.data ?? [], 'public/shifts/live');
    },

    getQualityToday: async (): Promise<PublicQuality> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/public/quality/today',
        );
        return validate(PublicQualitySchema, res.data, 'public/quality/today');
    },

    getProductionToday: async (): Promise<ProductionToday> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/public/production-today',
        );
        return validate(ProductionTodaySchema, res.data, 'public/production-today');
    },
};
