import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * «Оплати → Премії» («ПР-2», P-85): the premium for exceeding the norm.
 *
 * Every amount and percent arrives as a string («1612.00», «108.4», «1.30») —
 * the server's Decimal, never a float — and the screen writes it through the
 * money formatter. Nothing here computes the premium: the server's
 * `services/premium.py` is the one place, and the payout pays what the page
 * showed or refuses with the new figure.
 */

export const PremiumSettingsSchema = z.object({
    coefficient: z.string(),
    threshold: z.number().int(),
    premium_from: z.string().nullable(),
    enabled: z.boolean(),
    /** «Премію не ввімкнено — задайте «Премія діє з»» while the date is not set. */
    off_text: z.string().nullable(),
});
export type PremiumSettings = z.infer<typeof PremiumSettingsSchema>;

export const PremiumDaySchema = z.object({
    date: z.string(),
    kind: z.enum(['counted', 'debit', 'no_hours', 'no_norm']),
    /** The day's words when it does not count as an ordinary day: «явку не відмічено», «без норми». */
    note: z.string().nullable(),
    percent: z.string().nullable(),
    debit_percent: z.string().nullable(),
    hours: z.string().nullable(),
    rate: z.string().nullable(),
    /** The day's signed Δ in hryvnias; null on a day that does not count. */
    delta: z.string().nullable(),
});
export type PremiumDay = z.infer<typeof PremiumDaySchema>;

const PeriodFields = {
    start: z.string().nullable(),
    end: z.string(),
    enabled: z.boolean(),
    coefficient: z.string(),
    threshold: z.number().int(),
    counted_days: z.number().int(),
    waiting_days: z.number().int(),
    percent: z.string().nullable(),
    base: z.string(),
    amount: z.string().nullable(),
    payable: z.boolean(),
    /** Why it cannot be paid, in the words the button shows; null when it can. */
    reason: z.string().nullable(),
    /** «01–07.11». */
    span: z.string().nullable(),
};

export const PremiumPeriodSchema = z.object({
    ...PeriodFields,
    days: z.array(PremiumDaySchema),
});
export type PremiumPeriod = z.infer<typeof PremiumPeriodSchema>;

export const PremiumReceiptSchema = z.object({
    id: z.number().int(),
    worker_id: z.number().int(),
    full_name: z.string().nullable(),
    date_from: z.string(),
    date_to: z.string(),
    span: z.string(),
    base_amount: z.string(),
    coefficient: z.string(),
    amount: z.string(),
    percent: z.string(),
    days_count: z.number().int(),
    paid_at: z.string(),
    paid_by: z.string().nullable(),
    voided_at: z.string().nullable(),
    voided_by: z.string().nullable(),
    void_reason: z.string().nullable(),
    note: z.string().nullable(),
    live: z.boolean(),
});
export type PremiumReceipt = z.infer<typeof PremiumReceiptSchema>;

const PersonFields = {
    worker_id: z.number().int(),
    full_name: z.string(),
    specialization: z.string().nullable(),
    post_label: z.string().nullable(),
    spec_order: z.number().int().nullable(),
    is_archived: z.boolean(),
};

export const PremiumPeopleSchema = z.object({
    end: z.string(),
    settings: PremiumSettingsSchema,
    people: z.array(
        z.object({
            ...PersonFields,
            ...PeriodFields,
            last_receipt: PremiumReceiptSchema.nullable(),
        }),
    ),
});
export type PremiumPeople = z.infer<typeof PremiumPeopleSchema>;
export type PremiumPersonRow = PremiumPeople['people'][number];

export const PremiumPersonSchema = z.object({
    worker: z.object({ ...PersonFields, own_hours_locked: z.boolean().optional() }),
    settings: PremiumSettingsSchema,
    period: PremiumPeriodSchema,
    receipts: z.array(PremiumReceiptSchema),
});
export type PremiumPerson = z.infer<typeof PremiumPersonSchema>;

interface Envelope {
    status: string;
    data: unknown;
}

export const premiumApi = {
    getPeople: async (end: string): Promise<PremiumPeople> => {
        const res = await api.get<Envelope>(`/api/v1/director/premiums?end=${end}`);
        return validate(PremiumPeopleSchema, res.data, 'director/premiums');
    },

    getPerson: async (workerId: number, end: string): Promise<PremiumPerson> => {
        const res = await api.get<Envelope>(
            `/api/v1/director/premiums/worker/${workerId}?end=${end}`,
        );
        return validate(PremiumPersonSchema, res.data, 'director/premiums/worker');
    },

    getSettings: async (): Promise<PremiumSettings> => {
        const res = await api.get<Envelope>('/api/v1/director/premiums/settings');
        return validate(PremiumSettingsSchema, res.data, 'director/premiums/settings');
    },

    /** The three numbers; the server checks each and journals «було → стало». */
    putSettings: async (settings: {
        coefficient: string;
        threshold: number;
        premium_from: string | null;
    }): Promise<PremiumSettings> => {
        const res = await api.put<Envelope>('/api/v1/director/premiums/settings', settings);
        return validate(PremiumSettingsSchema, res.data, 'director/premiums/settings');
    },

    /**
     * Pay the open period through `dateTo`. `expectedAmount` is the figure the
     * page showed: a period that moved since is refused with the new one.
     */
    pay: async (
        workerId: number,
        dateTo: string,
        expectedAmount: string,
        note?: string,
    ): Promise<PremiumReceipt> => {
        const res = await api.post<Envelope>(`/api/v1/director/premiums/worker/${workerId}`, {
            date_to: dateTo,
            expected_amount: expectedAmount,
            ...(note ? { note } : {}),
        });
        const data = validate(
            z.object({ receipt: PremiumReceiptSchema }),
            res.data,
            'director/premiums/worker POST',
        );
        return data.receipt;
    },

    /** Void with a reason: the receipt stays listed, its days return to the period. */
    void: async (payoutId: number, reason: string): Promise<PremiumReceipt> => {
        const res = await api.post<Envelope>(`/api/v1/director/premiums/payout/${payoutId}/void`, {
            reason,
        });
        const data = validate(
            z.object({ receipt: PremiumReceiptSchema }),
            res.data,
            'director/premiums/payout/void',
        );
        return data.receipt;
    },
};
