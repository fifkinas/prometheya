import { z } from 'zod';

import { api } from '@/api/client';
import { validate, validateList } from '@/api/validate';
import { BatteryColorSchema } from '@/lib/batteryColor';

/**
 * «Ж-8»: the battery colour groups and a card's own colour.
 *
 * Its own module rather than a corner of `director.api.ts`: the routes are
 * their own router on the server (`api/routers/battery_colors.py`), and the
 * catalogue module is edited by more hands than this one. Reading is the
 * catalogue's right (`view_all_logs`), every write `manage_system`.
 */
const BASE = '/api/v1/director/battery-colors';

/** One card in a group, with the shade its revision gives it right now. */
export const ColorGroupCardSchema = z.object({
    id: z.number().int(),
    name: z.string(),
    revision: z.number().int().nullable(),
    is_active: z.boolean(),
    color: BatteryColorSchema.nullable(),
});
export type ColorGroupCard = z.infer<typeof ColorGroupCardSchema>;

export const ColorGroupSchema = z.object({
    id: z.number().int(),
    name: z.string(),
    color: z.string(),
    cards: z.array(ColorGroupCardSchema),
});
export type ColorGroup = z.infer<typeof ColorGroupSchema>;

/** What a card's colour PATCH answers: the three facts the catalogue row carries. */
export const CardColorSchema = z.object({
    id: z.number().int(),
    color: BatteryColorSchema.nullable(),
    color_group: z.object({ id: z.number().int(), name: z.string() }).nullable(),
    color_override: z.string().nullable(),
});
export type CardColor = z.infer<typeof CardColorSchema>;

interface Envelope {
    status: string;
    data: unknown;
}

export const batteryColorsApi = {
    groups: async (): Promise<ColorGroup[]> => {
        const res = await api.get<Envelope>(BASE);
        return validateList(ColorGroupSchema, res.data ?? [], 'battery-colors');
    },

    createGroup: async (body: { name: string; color: string }): Promise<ColorGroup> => {
        const res = await api.post<Envelope>(BASE, body);
        return validate(ColorGroupSchema, res.data, 'battery-colors/create');
    },

    updateGroup: async (
        id: number,
        body: { name?: string; color?: string },
    ): Promise<{ id: number; name: string; color: string }> => {
        const res = await api.patch<Envelope>(`${BASE}/${id}`, body);
        return validate(
            z.object({ id: z.number().int(), name: z.string(), color: z.string() }),
            res.data,
            'battery-colors/update',
        );
    },

    deleteGroup: async (id: number): Promise<{ id: number; name: string; cards: number }> => {
        const res = await api.delete<Envelope>(`${BASE}/${id}`);
        return validate(
            z.object({ id: z.number().int(), name: z.string(), cards: z.number().int() }),
            res.data,
            'battery-colors/delete',
        );
    },

    /** Both halves every time: null is «без групи» / «без свого кольору». */
    setCardColor: async (
        batteryId: number,
        body: { color_group_id: number | null; color_override: string | null },
    ): Promise<CardColor> => {
        const res = await api.patch<Envelope>(`${BASE}/cards/${batteryId}`, body);
        return validate(CardColorSchema, res.data, 'battery-colors/card');
    },
};
