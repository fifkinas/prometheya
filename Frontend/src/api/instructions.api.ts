import { z } from 'zod';

import { api } from '@/api/client';
import { validate, validateList } from '@/api/validate';

/**
 * The instructions knowledge base («З-11», was «И-4»): the text, photographs,
 * videos and models a worker opens for a post or for an article.
 *
 * Every shape mirrors `services/instruction_service.py` field for field, and
 * for the reason `production.api.ts` gives: `validate` hands back the PARSED
 * payload, and zod strips any key a schema does not name — a field left out
 * here is a field no screen will ever see.
 *
 * Reads are open to anybody signed in and to a station tablet on the factory
 * LAN holding the kiosk cookie; writes are MANAGE_SYSTEM's. Refusals need
 * nothing here: `fetchClient` throws `ApiError` with the server's Ukrainian
 * `detail` as its message, and every one of those sentences is written to be
 * shown verbatim.
 */

const BASE = '/api/v1/instructions';

interface Envelope {
    status: string;
    data: unknown;
}

/** What an instruction is about. The Ukrainian words live in `features/instructions`. */
export const InstructionKindSchema = z.enum(['process', 'safety', 'quality', 'equipment']);
export type InstructionKind = z.infer<typeof InstructionKindSchema>;

export const INSTRUCTION_KINDS = InstructionKindSchema.options;

export const MediaKindSchema = z.enum(['photo', 'video', 'model3d']);
export type MediaKind = z.infer<typeof MediaKindSchema>;

/** A file's metadata, never its bytes: those come from `instructionMediaUrl`. */
export const InstructionMediaSchema = z.object({
    id: z.number().int(),
    instruction_id: z.number().int(),
    kind: MediaKindSchema,
    content_type: z.string(),
    filename: z.string(),
    bytes: z.number().int(),
    /** The ETag the file is served with; the URL carries a piece of it. */
    sha256: z.string(),
    /** A model has no thumbnail; a photo and a video (its poster) do. */
    has_thumb: z.boolean(),
    display_order: z.number().int(),
    created_at: z.string(),
});
export type InstructionMedia = z.infer<typeof InstructionMediaSchema>;

/**
 * One row of the list: everything but the body.
 *
 * `spec_label` and `battery_name` are sent on every list row and single read
 * since 11.09.2026 — null when the instruction has no post or no article, or
 * its battery card is gone. Kept `nullish` so an answer from an older server
 * still parses; a missing name falls back to the shipped post map and to the
 * battery id. See `features/instructions/instructionLabels.ts`.
 */
export const InstructionSummarySchema = z.object({
    id: z.number().int(),
    title: z.string(),
    kind: InstructionKindSchema,
    spec_code: z.string().nullable(),
    battery_id: z.number().int().nullable(),
    display_order: z.number().int(),
    is_published: z.boolean(),
    created_at: z.string(),
    updated_at: z.string(),
    media: z.array(InstructionMediaSchema),
    spec_label: z.string().nullish(),
    battery_name: z.string().nullish(),
});
export type InstructionSummary = z.infer<typeof InstructionSummarySchema>;

/** One instruction as GET /{id} and every write answer it: the list row plus the body. */
export const InstructionSchema = InstructionSummarySchema.extend({
    body_md: z.string(),
});
export type Instruction = z.infer<typeof InstructionSchema>;

/** The list's filters. Absent means «any»; the server applies each one given. */
export interface InstructionFilters {
    spec_code?: string;
    battery_id?: number;
    kind?: InstructionKind;
}

export interface InstructionCreateBody {
    title: string;
    body_md: string;
    kind: InstructionKind;
    spec_code: string | null;
    battery_id: number | null;
    is_published: boolean;
}

/**
 * Only what is sent is applied. An explicit null takes the instruction off a
 * post or an article (as long as the other one stays); for the rest a field
 * left out is «unchanged».
 */
export type InstructionUpdateBody = Partial<InstructionCreateBody>;

/**
 * The upload ceiling, the server's own `MAX_MEDIA_BYTES` (50 MiB).
 *
 * Checked here as well as there for the reason `MAX_UPLOAD_BYTES` is: a
 * director on factory Wi-Fi learns about a 300 MB video in a second instead
 * of after sending it.
 */
export const MAX_MEDIA_BYTES = 50 * 1024 * 1024;

/**
 * What the file picker offers. The server decides by the bytes and never by
 * the type (`instruction_service.detect_kind`): JPEG, PNG or WebP photos; MP4,
 * MOV or WebM video; a binary glTF model. The list only keeps the picker from
 * offering a PDF the server would refuse.
 */
export const MEDIA_ACCEPT =
    'image/jpeg,image/png,image/webp,video/mp4,video/quicktime,video/webm,.glb,model/gltf-binary';

/** The server's 413, word for word: the same file must not get two sentences. */
export const MEDIA_TOO_LARGE = 'Файл більший за 50 МБ. Стисніть відео або заріжте зайве.';

/** The server's refusal of an instruction addressed to nobody, word for word. */
export const SCOPE_MISSING =
    'Інструкція має належати посаді або виробу - інакше її ніхто не знайде.';

/** The server's refusal of a blank title, word for word. */
export const TITLE_BLANK = 'Назва інструкції порожня. Напишіть, про що вона.';

/** `instructions.title` is String(160). */
export const TITLE_MAX = 160;

/**
 * «4,4 МБ» or «512 КБ», exactly as the server's `_size` writes a size: the
 * decimal separator in Ukrainian is a comma.
 */
export function formatMediaSize(byteCount: number): string {
    const mib = 1024 * 1024;
    if (byteCount >= mib) return `${(byteCount / mib).toFixed(1).replace('.', ',')} МБ`;
    return `${Math.max(1, Math.floor(byteCount / 1024))} КБ`;
}

/**
 * The file, as an `<img src>`, a `<video src>` or the model loader's URL.
 *
 * Relative for the reason `catalogMediaUrl` is: a relative path rides the vite
 * proxy in development and nginx in production, same-origin both times, so the
 * session cookie — or a station's kiosk cookie — goes with it, and `img-src
 * 'self'` / `media-src 'self'` allow it. The route answers `no-cache` with the
 * sha256 as its ETag, so the `?v=` is not what keeps it fresh; it is what tells
 * `CatalogThumb` a replaced file is a different picture.
 */
export function instructionMediaUrl(media: Pick<InstructionMedia, 'id' | 'sha256'>): string {
    return `${BASE}/media/${media.id}?v=${media.sha256.slice(0, 16)}`;
}

/** The 512 px WebP a strip draws, or undefined for a file that has none (a model). */
export function instructionThumbUrl(
    media: Pick<InstructionMedia, 'id' | 'sha256' | 'has_thumb'>,
): string | undefined {
    if (!media.has_thumb) return undefined;
    return `${BASE}/media/${media.id}/thumb?v=${media.sha256.slice(0, 16)}`;
}

/** Only the filters that were given: an empty string or undefined is «any». */
function filterParams(filters: InstructionFilters): Record<string, string | number> {
    const params: Record<string, string | number> = {};
    if (filters.spec_code) params.spec_code = filters.spec_code;
    if (filters.battery_id !== undefined) params.battery_id = filters.battery_id;
    if (filters.kind) params.kind = filters.kind;
    return params;
}

export const instructionsApi = {
    /**
     * The list in the director's order, files as metadata, no bodies. Drafts
     * are in it for a MANAGE_SYSTEM holder and for nobody else.
     */
    list: async (filters: InstructionFilters = {}): Promise<InstructionSummary[]> => {
        const params = filterParams(filters);
        const res = await api.get<Envelope>(
            BASE,
            Object.keys(params).length > 0 ? { params } : undefined,
        );
        return validateList(InstructionSummarySchema, res.data, 'instructions');
    },

    /** One instruction with its markdown body. A draft is a 404 to everyone but its editors. */
    get: async (id: number): Promise<Instruction> => {
        const res = await api.get<Envelope>(`${BASE}/${id}`);
        return validate(InstructionSchema, res.data, 'instructions/one');
    },

    create: async (body: InstructionCreateBody): Promise<Instruction> => {
        const res = await api.post<Envelope>(BASE, body);
        return validate(InstructionSchema, res.data, 'instructions/create');
    },

    update: async (id: number, changes: InstructionUpdateBody): Promise<Instruction> => {
        const res = await api.put<Envelope>(`${BASE}/${id}`, changes);
        return validate(InstructionSchema, res.data, 'instructions/update');
    },

    /**
     * The ids of ONE list — a post's or an article's — in the order dragged.
     * One request and one statement on the server, however long the list.
     */
    reorder: (orderedIds: number[]) =>
        api.put<{ status: string }>(`${BASE}/order`, { ordered_ids: orderedIds }),

    /** The instruction and every file hung on it. Irreversible. */
    remove: (id: number) => api.delete<{ status: string }>(`${BASE}/${id}`),

    /**
     * Hang a photo, a video or a model on an instruction.
     *
     * The only path nginx lets carry 60m (a regex location that matches
     * `/api/v1/instructions/<id>/media` and nothing else), so the upload must
     * go exactly here. The ceiling is the route's own, for the reason
     * `catalogApi.uploadModel` passes its own: one file, one sentence.
     */
    uploadMedia: async (instructionId: number, file: File): Promise<InstructionMedia> => {
        const res = await api.upload<Envelope>(`${BASE}/${instructionId}/media`, file, {
            field: 'file',
            maxBytes: MAX_MEDIA_BYTES,
            tooLarge: MEDIA_TOO_LARGE,
        });
        return validate(InstructionMediaSchema, res.data, 'instructions/media');
    },

    /** One file off an instruction. Irreversible. */
    deleteMedia: (mediaId: number) => api.delete<{ status: string }>(`${BASE}/media/${mediaId}`),
};
