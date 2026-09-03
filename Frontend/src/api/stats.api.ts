import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * A worker's own print counters, shown in the phone cabinet.
 *
 * The backend substitutes the string "-" for a zero count, so every numeric
 * field is a union — that is not a modelling accident worth "fixing" on this
 * side, it is what the shop floor sees on the label counter.
 */
const CountSchema = z.union([z.number(), z.string()]);

/**
 * What the shift credited, as opposed to what came off a printer.
 *
 * `state` is the same three-way the control panel uses: «unmarked» is a state
 * of its own and not a kind of absence — before the foreman fills the shift in,
 * nobody has decided about this person yet, which is what every morning looks
 * like.
 *
 * No money in THIS payload, and that is now a division of labour rather than a
 * ban. The owner reversed the 25.08.2026 decision on 03.09.2026: the worker's
 * own pay lives in the cabinet, on the «Оплата» tab, served by
 * `GET /auth/profile/pay` and priced by the same module the office reads. This
 * summary stays hours and pieces because the two tabs answer two questions —
 * «мені явку поставили?» here, «скільки мені винні?» there.
 */
export const WorkSummarySchema = z.object({
    today: z.object({
        state: z.enum(['present', 'absent', 'unmarked']),
        hours: z.number(),
        minutes: z.number(),
        absence_reason: z.string().nullable(),
        pieces: z.number(),
    }),
    month: z.object({
        days: z.number(),
        hours: z.number(),
        minutes: z.number(),
        pieces: z.number(),
    }),
});
export type WorkSummary = z.infer<typeof WorkSummarySchema>;

export const WorkerStatsSchema = z.object({
    today: CountSchema,
    last_active: CountSchema,
    week_avg: CountSchema,
    trends: z.object({
        vs_last_active: z.number().nullable(),
        vs_week_avg: z.number().nullable(),
    }),
    work: WorkSummarySchema,
});
export type WorkerStats = z.infer<typeof WorkerStatsSchema>;

export const statsApi = {
    /**
     * The counters as of `date` — every window in the payload (the day's
     * block, the seven print days, the month, the trends) is computed as of it,
     * so the keys still named «today» mean «the day that was picked».
     *
     * Sent always rather than only when it differs from today: the value is
     * already in the query key, and a request whose shape changes with the
     * chosen day is one more thing to be wrong about. A day in the future is
     * refused by the server with «Цей день ще не настав» — the picker's `max`
     * keeps a thumb from reaching one, and the refusal covers everything else.
     */
    getWorkerStats: async (workerCode: string, date: string): Promise<WorkerStats> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/stats/${encodeURIComponent(workerCode)}?date=${encodeURIComponent(date)}`,
        );
        return validate(WorkerStatsSchema, res.data, 'stats/worker');
    },
};
