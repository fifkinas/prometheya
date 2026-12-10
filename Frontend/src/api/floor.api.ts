import { z } from 'zod';

import { api } from '@/api/client';
import { HallItemSchema } from '@/api/production.api';
import { validate } from '@/api/validate';

/**
 * The order partner's read of the floor («ЗВ-4», P-127):
 * `GET /api/v1/floor/live` (`Backend/api/routers/floor.py`).
 *
 * The server's response model is the allowlist — the hall plan with the
 * sitter, article and count per table, the foremen's states with who is on
 * shift, and the shelf with what each order lacks. No hours, reasons,
 * comments, phones, rates, journal or card, and no person's id: a name is all
 * the partner reads, «приховано» below the stealth gate.
 */

export const FloorTableSchema = z.object({
    id: z.number().int(),
    code: z.string(),
    label_uk: z.string(),
    station_kind: z.string().nullable(),
    is_active: z.boolean(),
    /** The sitter's name, «приховано» for a hidden person, null when free. */
    person: z.string().nullable(),
    /** The article of the table's last counted scan today. */
    article: z.string().nullable(),
    /** Today's scans of the table's main stage. */
    made: z.number().int(),
    /** «спаяно», «зварено»… — null when nothing was made today. */
    made_word: z.string().nullable(),
});
export type FloorTable = z.infer<typeof FloorTableSchema>;

export const ForemanStateSchema = z.object({
    name: z.string(),
    state: z.enum(['submitted', 'open', 'none']),
    word: z.string(),
});
export type ForemanState = z.infer<typeof ForemanStateSchema>;

export const FloorMaterialSchema = z.object({
    name: z.string(),
    unit: z.string(),
    quantity: z.number(),
    short: z.array(z.object({ order_number: z.string(), quantity: z.number() })),
});
export type FloorMaterial = z.infer<typeof FloorMaterialSchema>;

export const FloorOrderStockSchema = z.object({
    order_number: z.string(),
    status: z.enum(['ok', 'short', 'unknown']),
    short: z.array(z.object({ name: z.string(), unit: z.string(), quantity: z.number() })),
});
export type FloorOrderStock = z.infer<typeof FloorOrderStockSchema>;

export const FloorLiveSchema = z.object({
    as_of: z.string(),
    hall: z.object({
        items: z.array(HallItemSchema),
        tables: z.array(FloorTableSchema),
    }),
    today: z.object({
        on_shift: z.number().int(),
        people: z.array(z.string()),
        foremen: z.array(ForemanStateSchema),
        submitted: z.number().int(),
    }),
    shelf: z.object({
        materials: z.array(FloorMaterialSchema),
        orders: z.array(FloorOrderStockSchema),
    }),
});
export type FloorLive = z.infer<typeof FloorLiveSchema>;

export const floorApi = {
    live: async (): Promise<FloorLive> => {
        const data = await api.get<unknown>('/api/v1/floor/live');
        return validate(FloorLiveSchema, data, 'floor/live GET');
    },
};
