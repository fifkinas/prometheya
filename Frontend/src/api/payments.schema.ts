import { z } from 'zod';

/**
 * The two payloads the office panel and the worker's phone both read.
 *
 * They live here rather than in `director.api.ts` because the phone must not
 * import that module at all: `MobileAuth` and `ControlPanel` are separate lazy
 * chunks (App.tsx), and one shared `import` would drag the director's whole API
 * surface onto a worker's phone to render eight fields.
 *
 * One definition and not two copies, because the server builds both answers
 * from one place — `services/payments.py` for the days, `worker_requests.py`
 * for the asks — and two schemas that drifted apart would let the cabinet and
 * the office describe the same row differently.
 *
 * Money is a plain number on the wire (invariant 5): no route may declare a
 * Decimal in a `response_model`, so these arrive as JSON numbers.
 */

/**
 * What priced a day, or a person's rate now («Щ»): the amount per hour, the
 * name a person reads («Висока», «особиста», «вручну») and why — `personal`,
 * `post`, `default`, `manual`, or `receipt` for a line frozen on payment.
 */
export const DayRateSchema = z.object({
    amount: z.number(),
    label: z.string(),
    source: z.string(),
});
export type DayRate = z.infer<typeof DayRateSchema>;

/**
 * «БХ-5»: what a worked day is, money-wise. `paid` — a live receipt; `owed` —
 * no receipt and worked on or after «Виплати ведуться з»; `untracked` — no
 * receipt and the date is empty or later («до обліку виплат»).
 */
export const PayStateSchema = z.enum(['paid', 'owed', 'untracked']);
export type PayState = z.infer<typeof PayStateSchema>;

/**
 * A day's state; an older server sends no `pay_state`, and then every unpaid
 * day is a debt exactly as it was drawn before «БХ-5».
 */
export function payStateOf(day: { paid: boolean; pay_state?: PayState | undefined }): PayState {
    return day.pay_state ?? (day.paid ? 'paid' : 'owed');
}

/**
 * Whether a debt is counted at all: `payouts_from` null means the date
 * «Виплати ведуться з» is empty and no screen may claim a debt; absent (an
 * older server) means the old rule, so the screen draws as it did.
 */
export function debtCounted(payoutsFrom: string | null | undefined): boolean {
    return payoutsFrom !== null;
}

/** One worked day, as both «Оплати» and the cabinet's «Оплата» tab draw it. */
export const PayDaySchema = z.object({
    date: z.string(),
    hours: z.number(),
    spec_code: z.string(),
    spec_label: z.string(),
    /**
     * What the day is worth. For a settled day this is the figure from the
     * receipt rather than a fresh calculation — if the day was corrected after
     * it was paid, the amount handed over is the true one.
     */
    amount: z.number(),
    /**
     * «Щ»: the rate the day is priced at; for a settled day the one its
     * receipt line froze, null on a line paid before the rates list. Optional
     * so a rolled-back server still validates.
     */
    rate: DayRateSchema.nullish(),
    paid: z.boolean(),
    /** «БХ-5»; optional, so an older server still validates (`payStateOf`). */
    pay_state: PayStateSchema.optional(),
    payout_id: z.number().nullable(),
    /**
     * The pair frozen when the cash changed hands, for a settled day. Shown
     * beside the timesheet's figures when they disagree — a day corrected
     * after payment — because the difference is the fact worth arguing about.
     */
    receipt: z
        .object({
            hours: z.number(),
            amount: z.number(),
            /**
             * «Щ-7»: the whole receipt the day belongs to — its days named as
             * calendar runs, their count, the sum handed over. Optional, so a
             * rolled-back server still validates and the line is left out.
             */
            days: z.number().optional(),
            days_phrase: z.string().optional(),
            total: z.number().optional(),
        })
        .nullable(),
    /**
     * Who put the mark on this day, and when («Р-12»).
     *
     * «Мені не поставили» and «мені поставили не те» used to end with somebody
     * walking to the shop floor to ask which foreman had the tablet that
     * morning. A corrector outranks the submitter: a director who reopened the
     * day is who answers for what it says now.
     *
     * Null when the mark predates the column or the person who wrote it has
     * been deleted — the screen says so rather than inventing a name, because
     * the whole point of the line is that it settles an argument. Optional as
     * well, so a rolled-back server hides the line rather than failing
     * validation and showing no calendar at all.
     */
    marked_by: z.string().nullish(),
    marked_at: z.string().nullish(),
    /**
     * Receipts for this day that were cancelled («Ш-6»). A void is a status
     * since then, not a delete: the receipt stays, struck through, with who
     * cancelled it and when, and the day is a debt again. Optional, so a
     * rolled-back server that never sends it draws no line rather than no
     * calendar.
     */
    voided_receipts: z
        .array(
            z.object({
                payout_id: z.number(),
                hours: z.number(),
                amount: z.number(),
                voided_at: z.string(),
                // Absent from home («СК-45»: `/home/pay` drops other people's names).
                voided_by_name: z.string().nullable().default(null),
            }),
        )
        .optional(),
    /**
     * «Р-27y» (P-228 D3): the day is on Drive now, so a change of its hours
     * asks for the reason in the same window. Absent from an older server: the
     * window then learns it from the refused press, as before.
     */
    exported: z.boolean().optional(),
});
export type PayDay = z.infer<typeof PayDaySchema>;
export type VoidedReceipt = NonNullable<PayDay['voided_receipts']>[number];

/**
 * One ask from a phone and whatever the office answered.
 *
 * `kind` and `status` stay the server's English codes; every Ukrainian word a
 * person reads is composed on this side. `resolution_comment` is the office's
 * own sentence and is rendered verbatim — a decline without one is refused by
 * the server, so a closed row always says why.
 */
export const WorkerRequestFileSchema = z.object({
    id: z.number(),
    kind: z.enum(['photo', 'video']),
    content_type: z.string(),
    byte_count: z.number(),
    filename: z.string(),
    width: z.number().nullable().optional(),
    height: z.number().nullable().optional(),
    duration_ms: z.number().nullable().optional(),
    created_at: z.string().nullable().optional(),
});
export type WorkerRequestFile = z.infer<typeof WorkerRequestFileSchema>;

/** The three written kinds of «Звернення» («ЗК», P-180 D1); the other three are the pay asks. */
export const WRITTEN_KINDS = ['bug', 'pay', 'other'] as const;
export type WrittenKind = (typeof WRITTEN_KINDS)[number];

export const WorkerRequestSchema = z.object({
    id: z.number(),
    worker_id: z.number().nullable(),
    worker_name: z.string(),
    kind: z.enum(['payout', 'raise', 'dispute', 'pay', 'other', 'bug']),
    /** Only a dispute names a day; the CHECK behind it makes that structural. */
    work_date: z.string().nullable(),
    message: z.string().nullable(),
    status: z.enum(['open', 'resolved', 'declined']),
    created_at: z.string().nullable(),
    resolved_at: z.string().nullable(),
    // Absent from the home read: who answered is another person.
    resolved_by_name: z.string().nullable().optional(),
    resolution_comment: z.string().nullable(),
    // «ЗК-1»: the rest is optional so an older server still parses. The office
    // gets all of it; the author gets `seen_at` and the files, never the
    // reader's name or the hand-over; the home read gets a file COUNT only.
    worker_post: z.string().nullable().optional(),
    context: z.record(z.string(), z.unknown()).nullable().optional(),
    seen_at: z.string().nullable().optional(),
    seen_by_name: z.string().nullable().optional(),
    handed_at: z.string().nullable().optional(),
    handed_by_name: z.string().nullable().optional(),
    handed_from: z.enum(WRITTEN_KINDS).nullable().optional(),
    files: z.array(WorkerRequestFileSchema).optional(),
    file_count: z.number().optional(),
});
export type WorkerRequest = z.infer<typeof WorkerRequestSchema>;
export type WorkerRequestKind = WorkerRequest['kind'];

/** D2a: for each written kind, the posts that will read it, from the server. */
export const RequestReadersSchema = z.record(z.string(), z.array(z.string()));
export type RequestReaders = z.infer<typeof RequestReadersSchema>;
