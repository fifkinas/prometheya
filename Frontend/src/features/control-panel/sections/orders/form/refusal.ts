import { z } from 'zod';

import { ApiError } from '@/api/client';
import { stationErrorText } from '@/features/stations/stationErrors';

/**
 * Where a refusal of the order form stands («У-9b» / «У-9a», P-167 D10).
 *
 * The server says it beside `detail`: `where: {field, battery_id?}` for a
 * refusal about one field or one line. The form puts the server's own
 * sentence there; a refusal with no `where` stands above the press. The words
 * stay the server's — one wording, two places it can stand.
 */

export const OrderFieldSchema = z.enum([
    'customer',
    'external_number',
    'due_date',
    'note',
    'items',
    // «ЗВ-5»: «Етапи зі сканером» — the server refuses an order with no tick.
    'route',
]);
export type OrderField = z.infer<typeof OrderFieldSchema>;

const WhereSchema = z.object({
    where: z.object({
        field: OrderFieldSchema,
        battery_id: z.number().int().nullable().optional(),
    }),
});

export interface Refusal {
    text: string;
    field: OrderField | null;
    batteryId: number | null;
}

export function refusalOf(error: unknown): Refusal {
    const text = stationErrorText(error);
    if (!(error instanceof ApiError)) return { text, field: null, batteryId: null };
    const parsed = WhereSchema.safeParse(error.data);
    if (!parsed.success) return { text, field: null, batteryId: null };
    return {
        text,
        field: parsed.data.where.field,
        batteryId: parsed.data.where.battery_id ?? null,
    };
}

/** The id an element carries so a refusal can scroll to it. */
export const refusalAnchor = (field: OrderField, batteryId: number | null = null): string =>
    batteryId === null ? `order-form-${field}` : `order-form-line-${String(batteryId)}`;

/**
 * Bring the refused field into view once it is drawn — centred, never
 * smooth (the owner's rule: no smooth scrolling anywhere).
 */
export function scrollToRefusal(refusal: Refusal): void {
    if (refusal.field === null) return;
    const anchor = refusalAnchor(refusal.field, refusal.batteryId);
    window.setTimeout(() => {
        document.getElementById(anchor)?.scrollIntoView?.({ block: 'center' });
    }, 0);
}
