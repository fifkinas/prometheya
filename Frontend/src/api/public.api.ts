import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * The sessionless routes under `/api/v1/public`.
 *
 * They were built for the shop-floor TV (`/tv`, retired 11.11.2026, «Р-27b»)
 * and deliberately expose less than their authenticated counterparts: counts,
 * no names, no payroll numbers and no pay rates. Since the TV went, their only
 * reader is «Огляд» in «Панель» (`features/panel-overview`). The TV's
 * leaderboard and shift-list reads went with it.
 */

/**
 * Today's quality, for the defect card of «Огляд».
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
 * Four counts and no names, for the same reason the quality tile has none:
 * who scanned what is the foreman's dashboard, behind a right, and never the
 * wall.
 *
 * «Зібрано» counted minted labels and was taken off the wall («П-0»,
 * 19.09.2026): printing a sticker is not assembling a pack, and the screen
 * the whole shop reads is the last place to blur the two. It is back with
 * «П-1» (20.09.2026) counting what the word says — packs scanned on a
 * filled holder at the assembly bench. Expect it below «Зварено» for the
 * first days: the racks filled before that deploy drain through welding
 * having never been scanned at assembly.
 */
export const ProductionTodaySchema = z.object({
    assembled: z.number().int(),
    welded: z.number().int(),
    soldered: z.number().int(),
    ready: z.number().int(),
});
export type ProductionToday = z.infer<typeof ProductionTodaySchema>;

export const publicApi = {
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
