import { z } from 'zod';

import { api, API_BASE_URL } from '@/api/client';
import { HallItemSchema } from '@/api/production.api';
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
 * `text` a note that keeps its lines; `table` a grid of single-line cells;
 * `workplace` a table of the floor with today's rule for it («И-6d»).
 */
export const PersonnelItemKindSchema = z.enum(['person', 'frame', 'text', 'table', 'workplace']);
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
    /** A table card («И-6d»): the `workplaces` row it stands for. */
    workplace_id: z.number().int().nullish(),
    /** …or, for a table still on paper («Я-1»), the scheme's code for it. */
    planned_code: z.string().nullish(),
    /** Who may sit there that day, by name: up to three worker ids. */
    people: z.array(z.number().int()).nullish(),
    /** …or by post: post codes. Neither = «Будь-хто». */
    posts: z.array(z.string()).nullish(),
    /**
     * «Будь-хто» said on the card, over a zone that names posts (review of
     * «Я», 17.10.2026): kept by the server only while people and posts are empty.
     */
    open_to_all: z.boolean().nullish(),
    /** One line on the card, up to 120 characters. */
    note: z.string().nullish(),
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

/** The hall's scheme under every plan («Я-1»): the `hall` document's version and items. */
export const BoardSchemeSchema = z.object({
    version: z.number().int(),
    items: z.array(HallItemSchema),
});
export type BoardScheme = z.infer<typeof BoardSchemeSchema>;

/** Who sits at a table now, from the open binding: today's plan only. */
export const LiveSeatSchema = z.object({
    full_name: z.string(),
    since: z.string().nullable(),
});
export type LiveSeat = z.infer<typeof LiveSeatSchema>;

/** Version 0 with no items and nobody's name is a board nobody has saved yet. */
export const PersonnelBoardSchema = z.object({
    key: z.string(),
    version: z.number().int(),
    items: z.array(PersonnelItemSchema),
    updated_by_name: z.string().nullable(),
    updated_at: z.string().nullable(),
    /** A day with no plan of its own: the default's items, offered as its draft. */
    from_default: z.boolean().optional(),
    /** The hall's scheme the plan is drawn over; absent in an answer from before «Я». */
    scheme: BoardSchemeSchema.optional(),
    /** Today's plan only: workplace id → who sits there now. */
    live: z.record(z.string(), LiveSeatSchema).optional(),
});
export type PersonnelBoard = z.infer<typeof PersonnelBoardSchema>;

/** One table of the floor as the board's cards read it, and its box on the hall plan. */
export const BoardTableSchema = z.object({
    id: z.number().int(),
    code: z.string(),
    label_uk: z.string(),
    station_kind: z.string().nullable(),
    is_active: z.boolean(),
    hall: z.object({ x: z.number(), y: z.number(), w: z.number(), h: z.number() }).nullable(),
});
export type BoardTable = z.infer<typeof BoardTableSchema>;

export const BoardTablesSchema = z.object({
    tables: z.array(BoardTableSchema),
    posts: z.array(z.object({ code: z.string(), label_uk: z.string() })),
});
export type BoardTables = z.infer<typeof BoardTablesSchema>;

const DaysSchema = z.object({ days: z.array(z.string()) });

/** `null` is «Типовий план»; a date is that day's own plan. */
const dayQuery = (day: string | null) => (day ? `?day=${day}` : '');

export const personnelApi = {
    getBoard: async (day: string | null = null): Promise<PersonnelBoard> => {
        const res = await api.get<Envelope>(`${BASE}/board${dayQuery(day)}`);
        return validate(PersonnelBoardSchema, res.data, 'personnel/board');
    },

    /**
     * The whole board, and the version it was drawn over. Version 0 creates
     * the row; a save over an older version comes back as a 409 whose `code`
     * is `stale_version` and whose sentence names who saved last.
     */
    saveBoard: async (
        version: number,
        items: PersonnelItem[],
        day: string | null = null,
    ): Promise<PersonnelBoard> => {
        const res = await api.put<Envelope>(`${BASE}/board${dayQuery(day)}`, { version, items });
        return validate(PersonnelBoardSchema, res.data, 'personnel/board/save');
    },

    /** The days from a week back on that have a plan of their own: the strip's dots. */
    getDays: async (): Promise<string[]> => {
        const res = await api.get<Envelope>(`${BASE}/days`);
        return validate(DaysSchema, res.data, 'personnel/days').days;
    },

    /** Every table, where the hall plan puts it, and the posts a card may name. */
    getTables: async (): Promise<BoardTables> => {
        const res = await api.get<Envelope>(`${BASE}/tables`);
        return validate(BoardTablesSchema, res.data, 'personnel/tables');
    },

    /**
     * «Завантажити Excel» («И-6f»): the plan, «Без столу» and «Вільні столи».
     * An address the browser opens in a new tab rather than a blob: the session
     * cookie travels with it and the file name comes from the server.
     */
    exportUrl: (day: string | null = null): string =>
        `${API_BASE_URL}${BASE}/board/export.xlsx${dayQuery(day)}`,
};
