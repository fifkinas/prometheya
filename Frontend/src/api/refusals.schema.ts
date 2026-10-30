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

/**
 * One refusal kept for good («КЯ-2», 25.10.2026): `scan_refusals` as the panel
 * reads it. `worker_id` and `worker_name` are null for a free table; a card
 * deleted since keeps its name with a null id. `serial` holds ten digits,
 * `scanned_text` what a scanner typed that was not; a badge refusal has neither.
 */
export const RefusalRowSchema = z.object({
    id: z.number().int(),
    at: z.string().nullable(),
    workplace_code: z.string().nullable(),
    workplace_label: z.string().nullable(),
    worker_id: z.number().int().nullable(),
    worker_name: z.string().nullable(),
    serial: z.string().nullable(),
    scanned_text: z.string().nullable(),
    route: z.string(),
    reason: z.string(),
    detail: z.string(),
    source: z.string().nullable(),
});
export type RefusalRow = z.infer<typeof RefusalRowSchema>;

/** One person's or one table's total over the period, the classes the most first. */
const ByReasonSchema = z.record(z.string(), z.number().int());

/**
 * «Відмови за період» (GET /production/refusals): the rows newest first, cut
 * at the server's cap (`capped`, with `rows_total` the reader's rows before
 * the cut), and the totals per person — in the plant's order of people, the
 * free table last — and per table. Since «КЯ-16» the rows and the totals per
 * person are the reader's own people; `total` and the tables stay the plant's.
 */
export const PeriodRefusalsSchema = z.object({
    start: z.string(),
    end: z.string(),
    total: z.number().int(),
    rows_total: z.number().int().optional(),
    capped: z.boolean(),
    rows: z.array(RefusalRowSchema),
    by_person: z.array(
        z.object({
            worker_id: z.number().int().nullable(),
            worker_name: z.string().nullable(),
            total: z.number().int(),
            by_reason: ByReasonSchema,
        }),
    ),
    by_table: z.array(
        z.object({
            workplace_id: z.number().int().nullable(),
            workplace_code: z.string().nullable(),
            label_uk: z.string().nullable(),
            total: z.number().int(),
            by_reason: ByReasonSchema,
        }),
    ),
});
export type PeriodRefusals = z.infer<typeof PeriodRefusalsSchema>;

/** The person's card's one line («Відмов за період: N (…)»). */
export const PersonRefusalsSchema = z.object({
    total: z.number().int(),
    by_reason: ByReasonSchema,
});
export type PersonRefusals = z.infer<typeof PersonRefusalsSchema>;
