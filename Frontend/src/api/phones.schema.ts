import { z } from 'zod';

/**
 * A worker's known phones («СК-30»): one vocabulary for the three screens that
 * draw them. The person's cabinet, «Пристрої» in the panel and the foreman's
 * panel read different routes behind different gates, and the words on a row
 * must not depend on which door it came through.
 *
 * In a file of its own so `authService`, `devices.api` and `foreman.api` can all
 * hold it without importing each other.
 */

/** A new phone with no session yet, waiting for somebody to vouch for it. */
export const PhoneRequestSchema = z.object({
    request_id: z.string(),
    worker_id: z.number().int(),
    worker_name: z.string(),
    spec_order: z.number().int(),
    label: z.string(),
    place: z.string().nullable(),
    asked_at: z.string(),
});
export type PhoneRequest = z.infer<typeof PhoneRequestSchema>;

const KnownPhoneSchema = z.object({
    id: z.number().int(),
    label: z.string(),
    place: z.string().nullable(),
    first_seen_at: z.string(),
    last_seen_at: z.string(),
    state: z.enum(['trusted', 'pending', 'revoked']),
    trusted_at: z.string().nullable(),
    /** «перший вхід», «через Telegram», «зі старого телефону», «керівником». */
    trusted_word: z.string().nullable(),
    revoked_at: z.string().nullable(),
    revoked_reason: z.string().nullable(),
});

export const OwnPhoneSchema = KnownPhoneSchema.extend({
    is_current: z.boolean(),
    /**
     * The person's chat stands on this phone («СК-39»), so forgetting it takes the
     * chat along. Optional so a rolled-back server draws the screen it always drew.
     */
    binds_telegram: z.boolean().optional(),
});
export type OwnPhone = z.infer<typeof OwnPhoneSchema>;

export const PlantPhoneSchema = KnownPhoneSchema.extend({
    worker_id: z.number().int(),
    worker_name: z.string(),
    spec_order: z.number().int(),
});
export type PlantPhone = z.infer<typeof PlantPhoneSchema>;

/**
 * GET /auth/devices. `requests` is empty and `can_answer` false off a known phone.
 *
 * A known phone on probation («СК-35») sees the requests with `can_answer` false
 * and `can_answer_at`, the moment it may answer. Optional so a rolled-back server,
 * which answers without the field, draws the screen it always drew.
 */
export const MyPhonesSchema = z.object({
    status: z.string(),
    devices: z.array(OwnPhoneSchema),
    requests: z.array(PhoneRequestSchema),
    can_answer: z.boolean(),
    can_answer_at: z.string().nullable().optional(),
});
export type MyPhones = z.infer<typeof MyPhonesSchema>;

/** GET /admin/devices/phones: the people the reader may manage and see. */
export const PlantPhonesSchema = z.object({
    status: z.string(),
    requests: z.array(PhoneRequestSchema),
    phones: z.array(PlantPhoneSchema),
});
export type PlantPhones = z.infer<typeof PlantPhonesSchema>;

/** GET /foreman/device-requests: the holder's own people, requests only. */
export const ForemanPhoneRequestsSchema = z.object({
    status: z.string(),
    requests: z.array(PhoneRequestSchema),
});

/** «Замінити телефон», «Додати другий», «Ні» / «Відхилити». */
export type PhoneAnswer = 'replace' | 'add' | 'deny';

export const PhoneAnswerResultSchema = z.object({
    status: z.string(),
    result: z.enum(['trusted', 'denied']),
    /** How many of the person's other phones the answer ended. */
    replaced: z.number().int(),
});
export type PhoneAnswerResult = z.infer<typeof PhoneAnswerResultSchema>;

/** The old phone's answer: `ended_self` says this very phone was replaced. */
export const OwnPhoneAnswerResultSchema = PhoneAnswerResultSchema.extend({
    ended_self: z.boolean(),
    /** The answer took the person's chat with the phone it stood on («СК-39»). */
    chat_gone: z.boolean().optional(),
});
export type OwnPhoneAnswerResult = z.infer<typeof OwnPhoneAnswerResultSchema>;

/** «Android · Chrome, стіл A-1». The place is absent until a phone has one. */
export function phoneWhere(phone: { label: string; place: string | null }): string {
    return phone.place ? `${phone.label}, ${phone.place}` : phone.label;
}
