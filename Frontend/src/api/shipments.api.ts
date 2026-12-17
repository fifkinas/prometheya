import { z } from 'zod';

import { api } from '@/api/client';
import { OrderDetailSchema, OrderStatusSchema, type OrderDetail } from '@/api/orders.api';
import { validate } from '@/api/validate';

/**
 * «Відвантаження» («ЗВ-10», «ЗВ-11»): every truck of every order in one
 * register, and its correction.
 *
 * The rows are the ones the order page draws, by `services/shipment_register.py`;
 * a corrected count is a voided row beside the new one, so what was written
 * first is never lost. The correction answers the whole order, because a
 * changed count may close the order or put it back in work.
 */

const TruckLineSchema = z.object({
    shipment_id: z.number().int(),
    item_id: z.number().int(),
    battery_id: z.number().int(),
    article: z.string(),
    quantity: z.number().int(),
});
export type TruckLine = z.infer<typeof TruckLineSchema>;

const VoidedLineSchema = TruckLineSchema.extend({
    voided_at: z.string().nullable(),
    voided_by_name: z.string().nullable(),
    void_reason: z.string().nullable(),
});
export type VoidedLine = z.infer<typeof VoidedLineSchema>;

export const RegisterTruckSchema = z.object({
    id: z.number().int(),
    /** The truck's number inside its order. */
    number: z.number().int(),
    sent_at: z.string().nullable(),
    sent_by_name: z.string(),
    note: z.string().nullable(),
    waybill_number: z.string().nullable(),
    /** How many live scans of the waybill are kept beside it. */
    scans: z.number().int(),
    /**
     * «ЗВ-16»: those scans by name, so the row's clip opens each. Absent from
     * an older server: the clip then only counts.
     */
    scan_files: z
        .array(z.object({ id: z.number().int(), filename: z.string(), size_bytes: z.number() }))
        .optional(),
    rows: z.array(TruckLineSchema),
    voided_rows: z.array(VoidedLineSchema),
    /** Pieces that really left: the voided rows are not in it. */
    total: z.number().int(),
    voided: z.boolean(),
    order: z.object({
        id: z.number().int(),
        order_number: z.string().nullable(),
        customer: z.string(),
        external_number: z.string().nullable(),
        status: OrderStatusSchema,
    }),
});
export type RegisterTruck = z.infer<typeof RegisterTruckSchema>;

export const ShipmentRegisterSchema = z.object({
    trucks: z.array(RegisterTruckSchema),
    /** Over the whole filter, not over the page; voided trucks are left out. */
    summary: z.object({
        trucks: z.number().int(),
        pieces: z.number().int(),
        without_waybill: z.number().int(),
    }),
    next_cursor: z.string().nullable(),
    /** The server chose the period itself: nothing was asked for. */
    period_default: z.boolean(),
    date_from: z.string().nullable(),
    date_to: z.string().nullable(),
});
export type ShipmentRegister = z.infer<typeof ShipmentRegisterSchema>;

export type WaybillFilter = 'any' | 'with' | 'without';

export interface ShipmentFilter {
    /** A waybill, an order, a customer, an article or a date as people write it. */
    q?: string;
    date_from?: string;
    date_to?: string;
    waybill?: WaybillFilter;
}

/**
 * The truck as it should have been written. `items` are the counts the truck
 * should carry, not differences: 0 takes the article off, an article not named
 * is left alone. A key left out is unchanged; an empty `waybill_number` or
 * `note` clears it.
 */
export interface TruckCorrection {
    items: { battery_id: number; count: number }[];
    /** `YYYY-MM-DDTHH:MM`, read by the server as Kyiv time. */
    sent_at?: string;
    reason?: string;
    waybill_number?: string | null;
    note?: string | null;
}

interface Envelope {
    data: unknown;
}

const BASE = '/api/v1/shipments';

export const shipmentsApi = {
    /** One page; `cursor` is the `next_cursor` of the page before it. */
    register: async (
        filter: ShipmentFilter,
        page: { limit: number; cursor: string | null },
    ): Promise<ShipmentRegister> => {
        const q = filter.q?.trim();
        const res = await api.get<Envelope>(BASE, {
            params: {
                ...(q ? { q } : {}),
                ...(filter.date_from ? { date_from: filter.date_from } : {}),
                ...(filter.date_to ? { date_to: filter.date_to } : {}),
                ...(filter.waybill ? { waybill: filter.waybill } : {}),
                limit: page.limit,
                ...(page.cursor ? { cursor: page.cursor } : {}),
            },
        });
        return validate(ShipmentRegisterSchema, res.data, 'shipments');
    },

    /** «Змінити відправку»: refused whole, or written whole. */
    correct: async (truckId: number, body: TruckCorrection): Promise<OrderDetail> => {
        const res = await api.put<Envelope>(`${BASE}/${truckId}`, body);
        return validate(OrderDetailSchema, res.data, 'shipments/correct');
    },
};
