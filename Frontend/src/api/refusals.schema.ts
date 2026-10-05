import { z } from 'zod';

/**
 * A table's refused scans, as the server counts them («СК-2», 05.10.2026):
 * `Backend/services/scan_refusals.py`. The server keeps the class of each
 * refusal, never its sentence; the words for the classes live in
 * `features/production/refusals.ts`.
 *
 * `available: false` is Redis that could not answer — never a zero.
 */
export const TableRefusalsSchema = z.union([
    z.object({
        available: z.literal(true),
        total: z.number().int(),
        /** Only the classes that happened; a class absent here is zero. */
        by_reason: z.record(z.string(), z.number().int()),
    }),
    z.object({ available: z.literal(false) }),
]);
export type TableRefusals = z.infer<typeof TableRefusalsSchema>;

/**
 * «Звірка»'s block for one day: every table refused that day, the most refused
 * first. `kept: false` is a day the counters no longer reach (older than a
 * week); `available: false` is Redis that could not answer. Either way
 * `tables` is empty, and the screen says which.
 */
export const DayRefusalsSchema = z.object({
    kept: z.boolean(),
    available: z.boolean(),
    tables: z.array(
        z.object({
            code: z.string(),
            label_uk: z.string(),
            total: z.number().int(),
            by_reason: z.record(z.string(), z.number().int()),
        }),
    ),
});
export type DayRefusals = z.infer<typeof DayRefusalsSchema>;
