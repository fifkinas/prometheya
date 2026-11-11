import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * The two count reads of «Огляд» in «Панель» (`features/panel-overview`).
 *
 * They sit under `/api/v1/director` behind `view_all_logs`, the right of the
 * page that reads them. Until «M2-31» (11.11.2026) they were sessionless
 * routes, built for the shop-floor TV (`/tv`, retired with «Р-27b»); that
 * router is closed, and no sessionless read carries a person's name any more.
 * The payloads did not change: counts, no names.
 */

/**
 * Today's quality, for the defect card of «Огляд».
 *
 * Three figures and no names: «хто накосячив» on a board is not a quality
 * system.
 */
export const QualityTodaySchema = z.object({
    good: z.number(),
    defect: z.number(),
    defect_rate: z.number(),
});
export type QualityToday = z.infer<typeof QualityTodaySchema>;

/**
 * Today's scanned production, for the output cards of «Огляд» (batch «З»).
 *
 * Four counts and no names, for the same reason the quality card has none:
 * who scanned what is the foreman's dashboard, behind its own right.
 *
 * «Зібрано» counted minted labels and was taken off the wall («П-0»,
 * 19.09.2026): printing a sticker is not assembling a pack. It is back with
 * «П-1» (20.09.2026) counting what the word says — packs scanned on a
 * filled holder at the assembly bench.
 */
export const ProductionTodaySchema = z.object({
    assembled: z.number().int(),
    welded: z.number().int(),
    soldered: z.number().int(),
    ready: z.number().int(),
});
export type ProductionToday = z.infer<typeof ProductionTodaySchema>;

export const overviewApi = {
    getQualityToday: async (): Promise<QualityToday> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/quality-today',
        );
        return validate(QualityTodaySchema, res.data, 'director/quality-today');
    },

    getProductionToday: async (): Promise<ProductionToday> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/production-today',
        );
        return validate(ProductionTodaySchema, res.data, 'director/production-today');
    },
};
