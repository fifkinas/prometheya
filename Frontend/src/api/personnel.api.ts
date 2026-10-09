import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * «Розподіл персоналу» («И-6»): the board a shift lead, the director or a
 * programmer arranges the plant's people on.
 *
 * One `canvas_documents` row beside the hall plan, with its own four kinds.
 * The server checks every item and copies a person card's name and post from
 * the worker's card on every save, so what the client sends for a person is
 * the worker id and where the card stands.
 */

const BASE = '/api/v1/personnel';

interface Envelope {
    status: string;
    data: unknown;
}

/**
 * `person` is one worker's card; `frame` a labelled rectangle behind cards;
 * `text` a note that keeps its lines; `table` a grid of single-line cells.
 */
export const PersonnelItemKindSchema = z.enum(['person', 'frame', 'text', 'table']);
export type PersonnelItemKind = z.infer<typeof PersonnelItemKindSchema>;

/** One payload shape for the four kinds, each key optional: a kind carries its own. */
export const PersonnelPayloadSchema = z.object({
    worker_id: z.number().int().nullish(),
    /** The worker's full name as of the last save — what a card shows once he is gone. */
    name_copy: z.string().nullish(),
    /** The post's label as of the last save. */
    post_copy: z.string().nullish(),
    label: z.string().nullish(),
    text: z.string().nullish(),
    rows: z.array(z.array(z.string())).nullish(),
});
export type PersonnelPayload = z.infer<typeof PersonnelPayloadSchema>;

export const PersonnelItemSchema = z.object({
    id: z.string(),
    kind: PersonnelItemKindSchema,
    x: z.number().int(),
    y: z.number().int(),
    w: z.number().int(),
    h: z.number().int(),
    z: z.number().int(),
    payload: PersonnelPayloadSchema,
});
export type PersonnelItem = z.infer<typeof PersonnelItemSchema>;

/** Version 0 with no items and nobody's name is a board nobody has saved yet. */
export const PersonnelBoardSchema = z.object({
    key: z.string(),
    version: z.number().int(),
    items: z.array(PersonnelItemSchema),
    updated_by_name: z.string().nullable(),
    updated_at: z.string().nullable(),
});
export type PersonnelBoard = z.infer<typeof PersonnelBoardSchema>;

export const personnelApi = {
    getBoard: async (): Promise<PersonnelBoard> => {
        const res = await api.get<Envelope>(`${BASE}/board`);
        return validate(PersonnelBoardSchema, res.data, 'personnel/board');
    },

    /**
     * The whole board, and the version it was drawn over. Version 0 creates
     * the row; a save over an older version comes back as a 409 whose `code`
     * is `stale_version` and whose sentence names who saved last.
     */
    saveBoard: async (version: number, items: PersonnelItem[]): Promise<PersonnelBoard> => {
        const res = await api.put<Envelope>(`${BASE}/board`, { version, items });
        return validate(PersonnelBoardSchema, res.data, 'personnel/board/save');
    },
};
