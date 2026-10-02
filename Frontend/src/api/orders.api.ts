import { z } from 'zod';

import { CatalogMediaSchema } from '@/api/catalog.api';
import { api } from '@/api/client';
import { validate, validateList } from '@/api/validate';

/**
 * «Замовлення» — the orders from Dnipro («У-2», 02.10.2026), as
 * `services/order_reads.py` answers them.
 *
 * Nothing about progress is a stored counter: `made` and `ready` are the
 * order's own packs read from the scan log at the moment of the request, so
 * the numbers the partner reads are the floor's and nobody types them. The
 * words of a correction («3S4P: 10 → 12 шт») come composed from the server in
 * `lines` — the panel draws them and never rewords them, so the screen and the
 * Telegram message cannot say it differently.
 */

export const OrderStatusSchema = z.enum(['placed', 'shipped', 'cancelled']);
export type OrderStatus = z.infer<typeof OrderStatusSchema>;

export const OrderItemSchema = z.object({
    battery_id: z.number().int(),
    /** The article as the label prints it — what both sides call the battery. */
    article: z.string(),
    display_name: z.string().nullable(),
    quantity: z.number().int(),
    /** Packs of this article on this order, per stage. */
    counts: z.record(z.string(), z.number().int()),
    /** Every stage but the spoiled ones: what a quantity cannot drop below. */
    made: z.number().int(),
    /** Through «ВТК». */
    ready: z.number().int(),
});
export type OrderItem = z.infer<typeof OrderItemSchema>;

export const OrderRevisionSchema = z.object({
    revision: z.number().int(),
    changed_by_name: z.string(),
    changed_at: z.string().nullable(),
    lines: z.array(z.string()),
    note: z.string().nullable(),
});
export type OrderRevision = z.infer<typeof OrderRevisionSchema>;

export const OrderSchema = z.object({
    id: z.number().int(),
    order_number: z.string().nullable(),
    status: OrderStatusSchema,
    customer: z.string(),
    external_number: z.string().nullable(),
    placed_by_name: z.string(),
    placed_at: z.string().nullable(),
    due_date: z.string().nullable(),
    note: z.string(),
    shipped_at: z.string().nullable(),
    shipped_by_name: z.string().nullable(),
    cancelled_at: z.string().nullable(),
    cancelled_by_name: z.string().nullable(),
    cancel_reason: z.string().nullable(),
    items: z.array(OrderItemSchema),
    total: z.number().int(),
    made: z.number().int(),
    ready: z.number().int(),
    /** The list's line under a corrected order; absent on the order page. */
    last_revision: OrderRevisionSchema.nullable().optional(),
});
export type Order = z.infer<typeof OrderSchema>;

export const OrderFileSchema = z.object({
    id: z.number().int(),
    kind: z.enum(['invoice', 'other']),
    filename: z.string(),
    content_type: z.string(),
    size_bytes: z.number().int(),
    uploaded_by_name: z.string(),
    uploaded_at: z.string().nullable(),
});
export type OrderFile = z.infer<typeof OrderFileSchema>;

/** What this viewer may do, decided by the server so the page keeps no copy of the rule. */
export const OrderActsSchema = z.object({
    may_edit: z.boolean(),
    may_cancel: z.boolean(),
    may_ship: z.boolean(),
    /** The sentence beside a greyed «Відвантажено»; null when it is not greyed. */
    ship_refusal: z.string().nullable(),
});
export type OrderActs = z.infer<typeof OrderActsSchema>;

export const OrderDetailSchema = OrderSchema.extend({
    revisions: z.array(OrderRevisionSchema),
    files: z.array(OrderFileSchema),
    acts: OrderActsSchema,
});
export type OrderDetail = z.infer<typeof OrderDetailSchema>;

/** A battery a new order may name — the catalogue's list is not the partner's to read. */
export const OrderArticleSchema = z.object({
    id: z.number().int(),
    name: z.string(),
    display_name: z.string().nullable(),
    cell_code: z.string().nullable(),
    manufacturer: z.string().nullable(),
    cells_series: z.number().int().nullable(),
    cells_parallel: z.number().int().nullable(),
    media: CatalogMediaSchema,
});
export type OrderArticle = z.infer<typeof OrderArticleSchema>;

export interface OrderDraft {
    customer: string;
    external_number: string | null;
    due_date: string | null;
    note: string;
    items: { battery_id: number; quantity: number }[];
}

export type OrderFileKind = OrderFile['kind'];

/** The route's own ceiling and sentence, so the browser refuses a big file in a second. */
export const ORDER_FILE_MAX_BYTES = 5 * 1024 * 1024;
const FILE_TOO_LARGE = 'Файл до 5 МБ — зменште його або зробіть PDF';

interface Envelope {
    status: string;
    data: unknown;
}

const BASE = '/api/v1/orders';

export const ordersApi = {
    list: async (status: OrderStatus): Promise<Order[]> => {
        const res = await api.get<Envelope>(`${BASE}?status=${status}`);
        return validateList(OrderSchema, res.data ?? [], 'orders');
    },

    get: async (id: number): Promise<OrderDetail> => {
        const res = await api.get<Envelope>(`${BASE}/${id}`);
        return validate(OrderDetailSchema, res.data, 'orders/one');
    },

    articles: async (): Promise<OrderArticle[]> => {
        const res = await api.get<Envelope>(`${BASE}/articles`);
        return validateList(OrderArticleSchema, res.data ?? [], 'orders/articles');
    },

    place: async (draft: OrderDraft): Promise<OrderDetail> => {
        const res = await api.post<Envelope>(BASE, draft);
        return validate(OrderDetailSchema, res.data, 'orders/place');
    },

    correct: async (
        id: number,
        draft: OrderDraft & { change_note: string | null },
    ): Promise<OrderDetail> => {
        const res = await api.put<Envelope>(`${BASE}/${id}`, draft);
        return validate(OrderDetailSchema, res.data, 'orders/correct');
    },

    cancel: async (id: number, reason: string): Promise<OrderDetail> => {
        const res = await api.post<Envelope>(`${BASE}/${id}/cancel`, { reason });
        return validate(OrderDetailSchema, res.data, 'orders/cancel');
    },

    ship: async (id: number): Promise<OrderDetail> => {
        const res = await api.post<Envelope>(`${BASE}/${id}/ship`);
        return validate(OrderDetailSchema, res.data, 'orders/ship');
    },

    attach: async (id: number, file: File, kind: OrderFileKind): Promise<OrderFile> => {
        const res = await api.upload<Envelope>(`${BASE}/${id}/files?kind=${kind}`, file, {
            maxBytes: ORDER_FILE_MAX_BYTES,
            tooLarge: FILE_TOO_LARGE,
        });
        return validate(OrderFileSchema, res.data, 'orders/files');
    },

    download: (id: number, file: OrderFile) =>
        api.download(`${BASE}/${id}/files/${file.id}`, file.filename),

    removeFile: (id: number, fileId: number) => api.delete(`${BASE}/${id}/files/${fileId}`),
};
