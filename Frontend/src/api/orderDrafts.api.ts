import { z } from 'zod';

import { api } from '@/api/client';
import { OrderRouteSchema } from '@/api/orders.api';
import { validate, validateList, validateStrict } from '@/api/validate';
import { BatteryColorSchema } from '@/lib/batteryColor';

/**
 * «Чернетки» («ЗВ-8», 14.12.2026): the orders a person began and has not
 * placed, as `services/order_drafts.py` keeps them.
 *
 * A draft is addressed by the form's own one-press token, the same UUID the
 * placement sends as `client_token`: that is how the placement takes the draft
 * away in its own transaction. Everybody sees only their own.
 */

/** One draft as a row of the list. */
export const DraftRowSchema = z.object({
    token: z.string(),
    updated_at: z.string().nullable(),
    customer: z.string(),
    /** «PRO-8S4P × 1 500, PRO-6S3P × 800»: the server's words, drawn as they come. */
    items: z.string(),
    total: z.number().int(),
    due: z.string().nullable(),
});
export type DraftRow = z.infer<typeof DraftRowSchema>;

const DraftLineSchema = z.object({
    battery_id: z.number().int(),
    article: z.string(),
    display_name: z.string().nullable(),
    color: BatteryColorSchema.nullable(),
    /** The card's picture as the form knew it; read again from the articles when it opens. */
    media: z
        .object({
            photo: z.string().nullable(),
            model3d: z.string().nullable(),
            model3d_thumb: z.string().nullable(),
        })
        .nullable(),
    quantity: z.string(),
    made: z.number(),
});

/** The form's fields as they travel; the server refuses a key it does not know. */
export const DraftPayloadSchema = z.object({
    customer: z.string(),
    external_number: z.string(),
    due: z.string(),
    note: z.string(),
    lines: z.array(DraftLineSchema),
    token: z.string().min(1),
    files: z.number().int().nonnegative(),
    /** «Етапи зі сканером»; a draft kept before them has none. */
    route: OrderRouteSchema.nullable().optional(),
    saved_at: z.string().nullable().optional(),
});
export type DraftPayload = z.infer<typeof DraftPayloadSchema>;

const SavedSchema = z.object({ token: z.string(), updated_at: z.string().nullable() });

interface Envelope {
    data: unknown;
}

const BASE = '/api/v1/order-drafts';

/**
 * A browser refuses a `keepalive` request over 64 KB, every such request in
 * flight counted together; a draft that big is sent as an ordinary one.
 */
const KEEPALIVE_MAX_BYTES = 48 * 1024;

export const orderDraftsApi = {
    list: async (): Promise<DraftRow[]> => {
        const res = await api.get<Envelope>(BASE);
        return validateList(DraftRowSchema, res.data ?? [], 'order-drafts');
    },

    /** Strict: a form opened over fields of another version would save them back broken. */
    get: async (token: string): Promise<DraftPayload> => {
        const res = await api.get<Envelope>(`${BASE}/${encodeURIComponent(token)}`);
        return validateStrict(DraftPayloadSchema, res.data, 'order-drafts/one');
    },

    /**
     * Writes the draft under its token and answers when it was written.
     *
     * `keepalive`, because the last save is sent by a page that is going away:
     * the person leaves, or the site takes a new build the moment the tab is
     * hidden (`lib/appUpdate.ts`), and an ordinary request dies with its page.
     */
    save: async (payload: DraftPayload): Promise<string> => {
        const size = new Blob([JSON.stringify(payload)]).size;
        const res = await api.put<Envelope>(
            `${BASE}/${encodeURIComponent(payload.token)}`,
            payload,
            { keepalive: size <= KEEPALIVE_MAX_BYTES },
        );
        const saved = validate(SavedSchema, res.data, 'order-drafts/save');
        return saved.updated_at ?? new Date().toISOString();
    },

    /** «Видалити»: gone for good; a second press is refused with 404. */
    remove: (token: string) => api.delete(`${BASE}/${encodeURIComponent(token)}`),
};
