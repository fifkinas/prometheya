import { z } from 'zod';

import { api } from '@/api/client';
import { validate, validateList } from '@/api/validate';

/**
 * «Принтери» → «Макети наклейок» («П-9»): the unit label and both battery
 * stickers laid out by hand, per kind and roll, every saved version kept.
 *
 * A layout is a template of fields, never the label itself: `field` names
 * what fills an element (the serial, the date, the article, a line somebody
 * typed), and the server fills it with each job's values. The server is the
 * one authority on whether a template fits its roll — it measures every field
 * at the longest value the data allows and answers a refusal in one sentence;
 * the editor only proposes.
 */

const BASE = '/api/v1/admin/label-layouts';

interface Envelope {
    status: string;
    data: unknown;
}

interface ListEnvelope extends Envelope {
    rolls?: unknown;
}

export const LayoutQrItemSchema = z.object({
    kind: z.literal('qr'),
    field: z.literal('qr'),
    x: z.number().int(),
    y: z.number().int(),
    /** Dots a module, 4–8: 0.5 mm to 1 mm at 8 dots a millimetre. */
    mul: z.number().int(),
});

export const LayoutTextItemSchema = z.object({
    kind: z.literal('text'),
    field: z.string(),
    x: z.number().int(),
    y: z.number().int(),
    font: z.string(),
    mult: z.number().int(),
    bold: z.boolean(),
    /** Only on a free line: what the person typed. */
    text: z.string().optional(),
});

export const LayoutItemSchema = z.discriminatedUnion('kind', [
    LayoutQrItemSchema,
    LayoutTextItemSchema,
]);
export type LayoutQrItem = z.infer<typeof LayoutQrItemSchema>;
export type LayoutTextItem = z.infer<typeof LayoutTextItemSchema>;
export type LayoutItem = z.infer<typeof LayoutItemSchema>;

export const LayoutVersionSchema = z.object({
    version: z.number().int(),
    is_active: z.boolean(),
    created_by_name: z.string().nullable(),
    created_at: z.string().nullable(),
    note: z.string(),
});
export type LayoutVersion = z.infer<typeof LayoutVersionSchema>;

const RollSchema = z.object({ w: z.number().int(), h: z.number().int() });
export type LayoutRoll = z.infer<typeof RollSchema>;

const MachineSchema = z.object({ code: z.string(), label_uk: z.string() });
export type LayoutMachine = z.infer<typeof MachineSchema>;

/** One kind on one roll, as the list card shows it. */
export const LayoutRowSchema = z.object({
    kind: z.string(),
    label_uk: z.string(),
    roll: RollSchema,
    /** The machines holding this roll that print this kind; empty when none does now. */
    printers: z.array(MachineSchema),
    active: LayoutVersionSchema.nullable(),
    versions: z.number().int(),
});
export type LayoutRow = z.infer<typeof LayoutRowSchema>;

/**
 * A roll some card holds, named by the machines holding it — every card, not
 * only the ones a kind prints on: «Додати макет для іншого рулону» («П-9b»).
 */
export const PlantRollSchema = z.object({
    w: z.number().int(),
    h: z.number().int(),
    printers: z.array(MachineSchema),
});
export type PlantRoll = z.infer<typeof PlantRollSchema>;

export interface LayoutList {
    rows: LayoutRow[];
    rolls: PlantRoll[];
}

/** The printing version of one kind on the roll a printer card was just saved with. */
export const RollLayoutSchema = z.object({
    kind: z.string(),
    label_uk: z.string(),
    version: z.number().int(),
});
export type RollLayout = z.infer<typeof RollLayoutSchema>;

const SavedPrinterSchema = z.object({
    data: z.object({
        width_mm: z.number().int(),
        height_mm: z.number().int(),
        layouts_on_roll: z.array(RollLayoutSchema),
    }),
});

/**
 * What the printer card's save says about layouts already made for its roll
 * («П-9b»): null when the answer carries none — a save that changed nothing
 * sends no list, and that is not a contract failure.
 */
export function savedRollLayouts(
    response: unknown,
): { roll: LayoutRoll; layouts: RollLayout[] } | null {
    const parsed = SavedPrinterSchema.safeParse(response);
    if (!parsed.success) return null;
    const { width_mm, height_mm, layouts_on_roll } = parsed.data.data;
    return { roll: { w: width_mm, h: height_mm }, layouts: layouts_on_roll };
}

export const LayoutFieldSchema = z.object({
    name: z.string(),
    caption: z.string(),
    /** Characters at the widest value the data allows; the free line is measured by its text. */
    widest: z.number().int(),
    optional: z.boolean(),
});
export type LayoutField = z.infer<typeof LayoutFieldSchema>;

/** Everything the editor needs to draw one kind on one roll. */
export const LayoutDetailSchema = z.object({
    kind: z.string(),
    label_uk: z.string(),
    roll: RollSchema,
    printers: z.array(MachineSchema),
    fields: z.array(LayoutFieldSchema),
    /** A character of each font at multiplier 1, in dots: [width, height]. */
    cells: z.record(z.string(), z.tuple([z.number().int(), z.number().int()])),
    /** The fonts whose cell is a measurement; the others are offered disabled. */
    measured_fonts: z.array(z.string()),
    dots_per_mm: z.number().int(),
    margin_dots: z.number().int(),
    /** Modules a side of the unit label's symbol (21); null on a kind without a QR. */
    qr_modules: z.number().int().nullable(),
    qr_quiet_modules: z.number().int(),
    mult_max: z.number().int(),
    mul_min: z.number().int(),
    mul_max: z.number().int(),
    free_max: z.number().int(),
    free_count_max: z.number().int(),
    /** The code's own layout for this roll as a template; a roll it cannot lay out is a 422. */
    code_items: z.array(LayoutItemSchema).nullable(),
    active_items: z.array(LayoutItemSchema).nullable(),
    active_version: z.number().int().nullable(),
    /** The newest version saved, 0 for none: what a save says it was drawn over. */
    newest_version: z.number().int(),
    versions: z.array(LayoutVersionSchema),
});
export type LayoutDetail = z.infer<typeof LayoutDetailSchema>;

export const LayoutPreviewSchema = z.object({
    /** The server's own picture of the draft, a PNG at three pixels a dot, base64. */
    png: z.string(),
    warnings: z.array(z.string()),
});
export type LayoutPreview = z.infer<typeof LayoutPreviewSchema>;

export interface LayoutDraft {
    w: number;
    h: number;
    items: LayoutItem[];
}

export const labelLayoutsApi = {
    list: async (): Promise<LayoutList> => {
        const res = await api.get<ListEnvelope>(BASE);
        return {
            rows: validateList(LayoutRowSchema, res.data, 'admin/label-layouts'),
            rolls: validateList(PlantRollSchema, res.rolls ?? [], 'admin/label-layouts/rolls'),
        };
    },

    /**
     * Any roll 10–300 mm opens, held by a card or not. A roll the kind cannot
     * be laid out on at all is a 422 in the builder's own sentence.
     */
    detail: async (kind: string, roll: LayoutRoll): Promise<LayoutDetail> => {
        const res = await api.get<Envelope>(`${BASE}/${kind}?w=${roll.w}&h=${roll.h}`);
        return validate(LayoutDetailSchema, res.data, 'admin/label-layouts/detail');
    },

    /** The draft drawn by the server, or its 422 sentence: the save would refuse the same. */
    preview: async (kind: string, draft: LayoutDraft): Promise<LayoutPreview> => {
        const res = await api.post<Envelope>(`${BASE}/${kind}/preview`, draft);
        return validate(LayoutPreviewSchema, res.data, 'admin/label-layouts/preview');
    },

    /**
     * The draft as the next version, printing from the next label on.
     * `over_version` is the newest version the editor opened on; a save over an
     * older one is a 409 whose `code` is `stale_version`.
     */
    save: async (
        kind: string,
        draft: LayoutDraft & { note: string; over_version: number },
    ): Promise<LayoutDetail> => {
        const res = await api.post<Envelope>(`${BASE}/${kind}`, draft);
        return validate(LayoutDetailSchema, res.data, 'admin/label-layouts/save');
    },

    /** A copy of an old version becomes the newest; version 0 hands the roll back to the code. */
    restore: async (kind: string, roll: LayoutRoll, version: number): Promise<LayoutDetail> => {
        const res = await api.post<Envelope>(`${BASE}/${kind}/restore`, { ...roll, version });
        return validate(LayoutDetailSchema, res.data, 'admin/label-layouts/restore');
    },

    /** One label of the unsaved draft, with the sample values, on a machine holding the roll. */
    testPrint: (kind: string, draft: LayoutDraft & { printer_code: string }) =>
        api.post<{ status: string; state: string; device: string }>(
            `${BASE}/${kind}/test-print`,
            draft,
        ),
};
