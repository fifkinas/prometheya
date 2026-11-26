/**
 * The photograph and the 3D model attached to a catalogue card.
 *
 * Three kinds of card own media — a battery article, a cell in the directory
 * and a warehouse material — and they are one module rather than three because
 * the routes differ only in a path segment, while everything that is easy to
 * get wrong (the `?v=`, the 6 MB ceiling, the refusal sentence) is identical.
 *
 * Reading is a URL builder with no `fetch` in it, exactly as `workerPhotos.api`
 * is: the thing that reads a picture is an `<img>` tag and the thing that reads
 * a model is `GLTFLoader`, and neither goes through the JSON client. Writing
 * does go through the client, because an upload has an answer worth reading —
 * the validator's report, or the Ukrainian sentence explaining the refusal.
 */

import { z } from 'zod';

import { api, ApiError, MAX_UPLOAD_BYTES } from './client';
import { MODEL_UPLOAD_DEADLINE_MS, type UploadProgress, xhrUpload } from './upload';
import { validate } from './validate';

/** Which catalogue the card belongs to. Matches the route's own path segment. */
export type CatalogOwnerKind = 'battery' | 'cell' | 'material';

/** A photograph, or a model. The card has room for one of each, never two. */
export type CatalogMediaKind = 'photo' | 'model3d';

/**
 * The three cache keys a list row carries.
 *
 * Every one of them is the first sixteen characters of a file's sha256, and
 * `null` means «this card has no such file» — the ordinary state, not an
 * error. `model3d_thumb` is separate from `model3d` because the thumbnail is
 * not made at upload: the viewer takes it in the browser after the first
 * render, so a model can exist for a while with no picture of it.
 */
export const CatalogMediaSchema = z.object({
    photo: z.string().nullable(),
    model3d: z.string().nullable(),
    model3d_thumb: z.string().nullable(),
});

export type CatalogMedia = z.infer<typeof CatalogMediaSchema>;

/**
 * What the validator measured, shown to the person who just uploaded.
 *
 * Every field is a measurement of the file that was sent. None of it is
 * decoration: an engineer reading «271 088 трикутників» against a ceiling of
 * 500 000 knows the next article will fit, and the texture count beside
 * «найбільше 512×512» tells him the resize step ran.
 */
export const UploadReportSchema = z.object({
    triangles: z.number().optional(),
    mesh_nodes: z.number().optional(),
    images: z.number().optional(),
    max_texture: z.tuple([z.number(), z.number()]).nullable().optional(),
    extensions: z.array(z.string()).optional(),
    materials_corrected: z.number().optional(),
    layers_resolved_by_material: z.number().optional(),
    layers_resolved_by_family: z.number().nullable().optional(),
    layers_other: z.number().nullable().optional(),
});

export type UploadReport = z.infer<typeof UploadReportSchema>;

/** One checkbox in the viewer: a layer code, its Ukrainian label, its size. */
export const CatalogLayerSchema = z.object({
    code: z.string(),
    label_uk: z.string(),
    node_count: z.number(),
    /**
     * Only on «Інше» («Ж-2c»): the CAD names no table and no family word
     * placed, as the server listed them. The viewer counts them; it never
     * matches a scene object by them.
     */
    unknown_parts: z.array(z.string()).optional(),
});

export type CatalogLayer = z.infer<typeof CatalogLayerSchema>;

export const UploadResultSchema = z.object({
    status: z.string(),
    data: z.object({
        kind: z.string(),
        v: z.string(),
        thumb_v: z.string().nullable(),
        byte_size: z.number(),
        report: UploadReportSchema,
        layers: z.array(CatalogLayerSchema).nullable().optional(),
        /** «Модель прийнято; N деталей без групи …» — accepted, with parts in «Інше». */
        warning: z.string().nullable().optional(),
    }),
});

export type UploadResult = z.infer<typeof UploadResultSchema>;

/**
 * The ceiling the route refuses at, and the sentence it refuses with.
 *
 * Both are copied from `Backend/services/catalog_media_service.py` on purpose
 * rather than fetched: the browser has to decide before it starts sending, and
 * the same file must not be described one way here and another way by the
 * server. When that module's number moves, this one moves with it.
 */
export const MAX_MODEL_BYTES = 6 * 1024 * 1024;

export const MODEL_TOO_LARGE =
    'Файл більший за 6 МБ. Пропустіть модель через конвеєр: resize 512 → webp → weld → quantize';

export const PHOTO_TOO_LARGE = 'Файл завеликий — оберіть фото до 10 МБ';

/**
 * The code beside the instant door's refusal of a model over 500 000 triangles
 * («Р-25d»): the panel sends the same file through the big door, where the
 * server simplifies it. `HEAVY_MODEL_CODE` in `catalog_media_service.py`.
 */
export const HEAVY_MODEL_CODE = 'model_needs_simplify';

/** What the file picker offers for each kind, so two screens cannot disagree. */
export const PHOTO_ACCEPT = 'image/jpeg,image/png,image/webp';
export const MODEL_ACCEPT = '.glb,model/gltf-binary';

/**
 * The big door's ceiling — a raw export the server compresses itself («Р-25»).
 *
 * Copied from `MAX_MODEL_UPLOAD_BYTES` in `Backend/services/model_jobs.py` for
 * the same reason `MAX_MODEL_BYTES` is: the browser refuses before it sends a
 * byte, and both sides describe the same file in the same words.
 */
export const MAX_MODEL_UPLOAD_BYTES = 500 * 1024 * 1024;

/** «145,8» — the server's `_megabytes`: MiB to one decimal, a comma. */
export function megabytes(byteCount: number): string {
    return (byteCount / (1024 * 1024)).toFixed(1).replace('.', ',');
}

/** The server's `upload_too_large_refusal`, word for word. */
export function modelUploadTooLarge(byteCount: number): string {
    return (
        `Файл ${megabytes(byteCount)} МБ — більше за 500 МБ. Експортуйте модель без зайвих ` +
        'вузлів або стисніть на ПК (scripts/model-pipeline).'
    );
}

/** The server's `NOT_A_GLB_REFUSAL`, so a file refused here reads as it would there. */
export const NOT_A_GLB =
    'Файл не є .glb (двійковим glTF 2.0). Експортуйте як .glb — не .gltf з папкою і не .obj';

/**
 * Whether the first twelve bytes are a binary glTF 2.0 header — the magic
 * `glTF` and a little-endian version 2.
 *
 * Read before a 500 MB upload starts, so a `.gltf` renamed to `.glb` or an
 * `.obj` is refused in a second rather than after ten minutes on the Wi-Fi.
 * The server checks the same header again; this is only the early word.
 */
export async function looksLikeGlb(file: Blob): Promise<boolean> {
    if (file.size < 12) return false;
    const head = new DataView(await file.slice(0, 12).arrayBuffer());
    // 0x46546C67 is «glTF» read as a little-endian uint32.
    return head.getUint32(0, true) === 0x46546c67 && head.getUint32(4, true) === 2;
}

/** The step the worker is on, written before each pass — seven, or eight with «спрощення». */
export const JobProgressSchema = z.object({
    step: z.number(),
    of: z.number(),
    name: z.string(),
    label: z.string(),
});

/**
 * The worker's notes on a job — the progress while it runs, the measurements
 * when it is ready, the refusal sentence when it failed. Every field is
 * optional because each state writes a different subset.
 */
export const JobReportSchema = z.object({
    progress: JobProgressSchema.optional(),
    steps: z.array(z.object({ name: z.string(), seconds: z.number() })).optional(),
    refusal: z.string().optional(),
    triangles: z.number().optional(),
    mesh_nodes: z.number().optional(),
    size_in: z.number().optional(),
    size_out: z.number().optional(),
    seconds: z.number().optional(),
    tool: z.string().optional(),
});

export type JobReport = z.infer<typeof JobReportSchema>;

export const PendingJobSchema = z.object({
    /** «Модель важка: …» while the server has yet to simplify a heavy upload. */
    notice: z.string().nullable().optional(),
    /** «Модель прийнято; N деталей без групи …» for a ready result with «Інше» («Ж-2c»). */
    warning: z.string().nullable().optional(),
    id: z.number(),
    status: z.enum(['queued', 'processing', 'ready', 'failed']),
    original_name: z.string(),
    size_in: z.number(),
    created_at: z.string().nullable(),
    started_at: z.string().nullable(),
    finished_at: z.string().nullable(),
    attempts: z.number(),
    report: JobReportSchema.nullable(),
    uploaded_by_name: z.string(),
    size_out: z.number().nullable(),
    sha256: z.string().nullable(),
    v: z.string().nullable(),
    layers: z.array(CatalogLayerSchema).nullable(),
});

export type PendingJob = z.infer<typeof PendingJobSchema>;

/** What the floor sees now — the confirmed model, or the one the 6 MB door stored. */
export const PendingLiveSchema = z.object({
    sha256: z.string(),
    byte_size: z.number(),
    uploaded_by_name: z.string(),
    updated_at: z.string().nullable(),
    confirmed_at: z.string().nullable(),
    confirmed_by_name: z.string().nullable(),
});

export type PendingLive = z.infer<typeof PendingLiveSchema>;

export const PendingStateSchema = z.object({
    job: PendingJobSchema.nullable(),
    worker_alive: z.boolean(),
    live: PendingLiveSchema.nullable(),
});

export type PendingState = z.infer<typeof PendingStateSchema>;

const PendingResultSchema = z.object({ status: z.string(), data: PendingStateSchema });

/**
 * The compressed file of a `ready` job, for the preview.
 *
 * Its own route rather than `catalogMediaUrl`: a pending model is never in
 * `catalog_media`, so the floor's reader cannot reach it. The digest makes
 * the answer immutable exactly as the live file's is.
 */
export function catalogPendingUrl(
    ownerKind: CatalogOwnerKind,
    ownerId: number,
    version: string,
): string {
    return `/api/v1/catalog/${ownerKind}/${ownerId}/model3d/pending/file?v=${version}`;
}

/**
 * The `<img src>` or the loader URL for one card's file, or undefined.
 *
 * Relative, and for the same reason `workerPhotoUrl` is: in development the
 * JSON base URL is a different origin from the dev server, a cross-origin
 * request sends no cookie, and the route would answer 401 — so every model in
 * development would be a grey box. A relative path rides the vite proxy in
 * development and nginx in production, same-origin both times, which is also
 * the only thing `img-src 'self'` and `connect-src 'self'` in the CSP allow.
 *
 * `version` undefined or null means the card has no such file, and the caller
 * gets `undefined` to hand straight to a placeholder. The `?v=` is load-bearing
 * in the other direction from `no-store` routes: this one answers
 * `immutable` for thirty days, so without the digest in the URL a replaced
 * model would never be re-fetched at all.
 */
export function catalogMediaUrl(
    ownerKind: CatalogOwnerKind,
    ownerId: number,
    kind: CatalogMediaKind,
    version: string | null | undefined,
    variant?: 'thumb',
): string | undefined {
    if (version == null) return undefined;
    const tail = variant === 'thumb' ? '/thumb' : '';
    return `/api/v1/catalog/${ownerKind}/${ownerId}/${kind}${tail}?v=${version}`;
}

/**
 * The picture a card shows in a list: the photograph if there is one, else the
 * snapshot of the model.
 *
 * The order is not arbitrary. A photograph is of the real thing on the real
 * bench; a snapshot is of a model of it. Where both exist the photograph is
 * the more honest picture of what the worker will actually hold.
 */
export function catalogThumbUrl(
    ownerKind: CatalogOwnerKind,
    ownerId: number,
    media: CatalogMedia | null | undefined,
): string | undefined {
    if (!media) return undefined;
    return (
        catalogMediaUrl(ownerKind, ownerId, 'photo', media.photo, 'thumb') ??
        catalogMediaUrl(ownerKind, ownerId, 'model3d', media.model3d_thumb, 'thumb')
    );
}

/**
 * «Налаштування моделі» («Р-25g-b»): which model the screen tunes.
 *
 * `live` is the model on the tables, `pending` the processed one that waits
 * for «Підтвердити». The contract is shared word for word with the server's
 * brief; the browser holds no rule logic and paints what `groups` says.
 */
export type TuningSubject = 'live' | 'pending';

/** A group's mark: what is wrong with it, or null when nothing is. */
export const TuningMarkSchema = z.enum(['unnamed', 'unrecognised', 'guessed']).nullable();

export type TuningMark = z.infer<typeof TuningMarkSchema>;

const TuningSideSchema = z.object({
    layer: z.string(),
    layer_label: z.string(),
    name_uk: z.string(),
});

export type TuningSide = z.infer<typeof TuningSideSchema>;

/** One part whose values differ from its group's row. */
export const TuningMemberSchema = TuningSideSchema.extend({
    pid: z.number(),
    draft: z.boolean(),
});

export type TuningMember = z.infer<typeof TuningMemberSchema>;

/**
 * Why one part is in its layer («Р-25h»): by its own name, by the part above
 * it (`name` is that part's CAD name), by its material (`name` is the
 * material), by a person's rule, or nothing placed it («Інше»).
 */
export const TuningReasonSchema = z.object({
    pid: z.number(),
    kind: z.enum(['name', 'ancestor', 'material', 'rule', 'other']),
    name: z.string().nullable(),
});

export type TuningReason = z.infer<typeof TuningReasonSchema>;

/**
 * One row of the tree: the parts sharing one key, AS THEY WILL BE once the
 * drafts are live, in display order. `pids` are glTF node indices.
 */
export const TuningGroupSchema = z.object({
    part: z.string(),
    cad_name: z.string(),
    count: z.number(),
    pids: z.array(z.number()),
    layer: z.string(),
    layer_label: z.string(),
    name_uk: z.string(),
    mark: TuningMarkSchema,
    guessed_word: z.string().nullable(),
    match_kind: z.enum(['name', 'appearance']),
    match_key: z.string(),
    draft: z.boolean(),
    was: TuningSideSchema.nullable(),
    members: z.array(TuningMemberSchema),
    // One per part, in `pids` order. Empty only from a server older than «Р-25h».
    reasons: z.array(TuningReasonSchema).default([]),
});

export type TuningGroup = z.infer<typeof TuningGroupSchema>;

export const TuningDraftSchema = z.object({
    id: z.number(),
    scope: z.string(),
    battery_id: z.number().nullable(),
    match_kind: z.string(),
    match_key: z.string(),
    media_sha: z.string().nullable(),
    layer_code: z.string().nullable(),
    name_uk: z.string().nullable(),
    state: z.string(),
    created_by_name: z.string(),
    created_at: z.string().nullable(),
    retired_at: z.string().nullable(),
    retired_by_name: z.string().nullable(),
    diff: z
        .object({
            part: z.string(),
            cad_name: z.string(),
            count: z.number(),
            pids: z.array(z.number()),
            before: TuningSideSchema,
            after: TuningSideSchema,
        })
        .nullable(),
});

export type TuningDraft = z.infer<typeof TuningDraftSchema>;

/** A layer's state in a stage view («Р-25g-c»): drawn, pale and untouchable, or not drawn. */
export const LayerStateSchema = z.enum(['shown', 'ghost', 'hidden']);

export type LayerState = z.infer<typeof LayerStateSchema>;

/** One stage's view: layer code → state. The file and the server keep the default's order. */
export const StageViewSchema = z.record(z.string(), LayerStateSchema);

export type StageView = z.infer<typeof StageViewSchema>;

/**
 * The tuning screen's stage row («Р-25g-c»): the defaults in code, the card's
 * saved differences, the effective result and what the tuned file carries
 * (null for a file stamped before the views existed).
 */
export const StageViewsBlockSchema = z.object({
    stages: z.array(z.object({ code: z.string(), label_uk: z.string() })),
    states: z.array(LayerStateSchema),
    defaults: z.record(z.string(), StageViewSchema),
    saved: z.record(z.string(), StageViewSchema),
    effective: z.record(z.string(), StageViewSchema),
    on_file: z.record(z.string(), StageViewSchema).nullable(),
});

export type StageViewsBlock = z.infer<typeof StageViewsBlockSchema>;

export const StageViewSavedSchema = z.object({
    stage: z.string(),
    changed: z.boolean(),
    saved: StageViewSchema,
    effective: StageViewSchema,
});

export const TuningStateSchema = z.object({
    subject: z.enum(['live', 'pending']),
    live: z
        .object({
            sha: z.string(),
            v: z.string(),
            confirmed_at: z.string().nullable(),
            confirmed_by_name: z.string().nullable(),
            updated_at: z.string().nullable(),
        })
        .nullable(),
    pending: z
        .object({
            job_id: z.number(),
            v: z.string(),
            original_name: z.string(),
            size_out: z.number().nullable(),
            finished_at: z.string().nullable(),
            uploaded_by_name: z.string(),
        })
        .nullable(),
    base_v: z.string(),
    geometry_sha: z.string(),
    stale: z.boolean(),
    groups: z.array(TuningGroupSchema),
    drafts: z.array(TuningDraftSchema),
    draft_count: z.number(),
    layers: z.array(z.object({ code: z.string(), label_uk: z.string() })),
    // Null only from a server older than «Р-25g-c»: the stage row is then absent.
    stage_views: StageViewsBlockSchema.nullable().default(null),
});

export type TuningState = z.infer<typeof TuningStateSchema>;

/** The body of one rule: a whole group by name or look, or one part by its node. */
export interface TuningRuleBody {
    subject: TuningSubject;
    match_kind: 'name' | 'appearance' | 'node';
    match_key: string;
    media_sha?: string;
    layer_code?: string;
    name_uk?: string;
    card_only?: boolean;
}

export const TuningPublishSchema = z.object({
    v: z.string(),
    changed: z.boolean(),
    published: z.number(),
    thumb_reset: z.boolean(),
});

export type TuningPublish = z.infer<typeof TuningPublishSchema>;

/** The confirm with drafts answers the stored model, plus how many drafts went live. */
export const ConfirmWithDraftsSchema = z.object({
    v: z.string(),
    published: z.number(),
});

export type ConfirmWithDrafts = z.infer<typeof ConfirmWithDraftsSchema>;

/**
 * One of the nine layers as «Назви деталей» on «Система» lists it («Р-25g-d»):
 * the label in force, the layer's own default, who changed it and when. The
 * label is the plant's — one switch reads the same on every table.
 */
export const LayerLabelSchema = z.object({
    code: z.string(),
    label_uk: z.string(),
    default_uk: z.string(),
    updated_by_name: z.string().nullable(),
    updated_at: z.string().nullable(),
});

export type LayerLabel = z.infer<typeof LayerLabelSchema>;

/** A plant rule — a name given to a CAD-named part, for every card that has it. */
export const PlantRuleSchema = z.object({
    id: z.number(),
    match_kind: z.string(),
    match_key: z.string(),
    layer_code: z.string().nullable(),
    name_uk: z.string().nullable(),
    state: z.string(),
    created_by_name: z.string(),
    created_at: z.string().nullable(),
    retired_at: z.string().nullable(),
    retired_by_name: z.string().nullable(),
});

export type PlantRule = z.infer<typeof PlantRuleSchema>;

/** How many plant rules «Назви деталей» asks for; a full answer says «Показано останні 200». */
export const PLANT_RULES_LIMIT = 200;

/** A confirmed battery model whose file is behind the rules in force. */
export const LaggingCardSchema = z.object({
    battery_id: z.number(),
    name: z.string(),
    v: z.string(),
    updated_at: z.string().nullable(),
});

export type LaggingCard = z.infer<typeof LaggingCardSchema>;

export const LaggingModelsSchema = z.object({
    count: z.number(),
    examined: z.number(),
    cut: z.boolean(),
    cards: z.array(LaggingCardSchema),
});

export type LaggingModels = z.infer<typeof LaggingModelsSchema>;

export const ModelRefreshSchema = z.object({
    v: z.string(),
    changed: z.boolean(),
    thumb_reset: z.boolean(),
});

export type ModelRefresh = z.infer<typeof ModelRefreshSchema>;

const statusData = (data: unknown): unknown =>
    data && typeof data === 'object' && 'data' in data ? data.data : data;

const base = (ownerKind: CatalogOwnerKind, ownerId: number): string =>
    `/api/v1/catalog/${ownerKind}/${ownerId}`;

export const catalogApi = {
    /**
     * Upload a photograph. Re-encoded to WebP by the server, never stored raw.
     */
    uploadPhoto: (ownerKind: CatalogOwnerKind, ownerId: number, file: File) =>
        api
            .upload<unknown>(`${base(ownerKind, ownerId)}/photo`, file, {
                field: 'file',
                maxBytes: MAX_UPLOAD_BYTES,
                tooLarge: PHOTO_TOO_LARGE,
            })
            .then((data) => UploadResultSchema.parse(data)),

    /**
     * Upload a 3D model.
     *
     * The ceiling passed here is the route's own, not the client default: a
     * model refused at 10 MB by the browser and at 6 MB by the server would
     * give the same file two different sentences, and the person would follow
     * the wrong one.
     */
    uploadModel: (ownerKind: CatalogOwnerKind, ownerId: number, file: File) =>
        api
            .upload<unknown>(`${base(ownerKind, ownerId)}/model3d`, file, {
                field: 'file',
                maxBytes: MAX_MODEL_BYTES,
                tooLarge: MODEL_TOO_LARGE,
            })
            .then((data) => UploadResultSchema.parse(data)),

    /**
     * The card picture of a model, taken by the viewer after its first render.
     *
     * Sent once, when a model has no `model3d_thumb` yet, so a modal closed
     * before the snapshot went up heals itself the next time somebody opens
     * the viewer. It is a PUT because it replaces one field of a row that
     * already exists.
     */
    uploadModelThumb: (ownerKind: CatalogOwnerKind, ownerId: number, snapshot: File) =>
        api
            .upload<unknown>(`${base(ownerKind, ownerId)}/model3d/thumb`, snapshot, {
                field: 'snapshot',
                method: 'PUT',
                maxBytes: MAX_UPLOAD_BYTES,
                tooLarge: PHOTO_TOO_LARGE,
            })
            .then((data) => UploadResultSchema.parse(data)),

    deleteMedia: (ownerKind: CatalogOwnerKind, ownerId: number, kind: CatalogMediaKind) =>
        api.delete<unknown>(`${base(ownerKind, ownerId)}/${kind}`),

    /** The card's queued model, whether the worker answers, and what the floor sees. */
    getPending: (ownerKind: CatalogOwnerKind, ownerId: number) =>
        api
            .get<unknown>(`${base(ownerKind, ownerId)}/model3d/pending`)
            .then((data) => PendingResultSchema.parse(data).data),

    /**
     * Send an export of up to 500 MB to the queue — the big door.
     *
     * The two refusals the server would give at the cap and at the header are
     * given here first, before a byte leaves: the size by `file.size`, the
     * format by the first twelve bytes. The body is raw (no multipart), so the
     * server streams it straight to its spool.
     */
    uploadPending: async (
        ownerKind: CatalogOwnerKind,
        ownerId: number,
        file: File,
        options: { onProgress?: (progress: UploadProgress) => void; signal?: AbortSignal } = {},
    ) => {
        if (file.size > MAX_MODEL_UPLOAD_BYTES) {
            throw new ApiError(413, { detail: modelUploadTooLarge(file.size) });
        }
        if (!(await looksLikeGlb(file))) {
            throw new ApiError(422, { detail: NOT_A_GLB });
        }
        const data = await xhrUpload<unknown>(
            `${base(ownerKind, ownerId)}/model3d/pending?name=${encodeURIComponent(file.name)}`,
            file,
            {
                method: 'PUT',
                contentType: 'model/gltf-binary',
                onProgress: options.onProgress,
                signal: options.signal,
                timeoutMs: MODEL_UPLOAD_DEADLINE_MS,
                tooLarge: modelUploadTooLarge(file.size),
            },
        );
        return PendingResultSchema.parse(data).data;
    },

    /** Put the ready job on the card — from now on the floor sees it. */
    confirmPending: (ownerKind: CatalogOwnerKind, ownerId: number) =>
        api
            .post<unknown>(`${base(ownerKind, ownerId)}/model3d/pending/confirm`)
            .then((data) => UploadResultSchema.parse(data)),

    /** Drop the job in any state, with its spool files. */
    deletePending: (ownerKind: CatalogOwnerKind, ownerId: number) =>
        api.delete<unknown>(`${base(ownerKind, ownerId)}/model3d/pending`),

    /**
     * «Підтвердити — показувати на столах» on the tuning screen: the ready
     * job goes on the card with the card's drafts made live in the same
     * stamp. `base_v` is the processed model the person tuned; another one
     * processed meanwhile is a 409 with the server's sentence.
     */
    confirmPendingWithDrafts: (ownerId: number, baseV: string) =>
        api
            .post<unknown>(`${base('battery', ownerId)}/model3d/pending/confirm`, {
                with_drafts: true,
                base_v: baseV,
            })
            .then((data) =>
                validate(ConfirmWithDraftsSchema, statusData(data), 'confirm with drafts'),
            ),

    /**
     * The tuning screen's state («Р-25g-b»). Reported, not refused, when the
     * shape drifts: the server half is built in parallel against the same
     * contract, and a renamed field must not blank the screen.
     */
    getTuning: (ownerId: number, subject: TuningSubject) =>
        api
            .get<unknown>(`${base('battery', ownerId)}/model3d/tuning?subject=${subject}`)
            .then((data) => validate(TuningStateSchema, statusData(data), 'model tuning')),

    /** One draft rule — one request per save on the screen. */
    putTuningRule: (ownerId: number, body: TuningRuleBody) =>
        api.put<unknown>(`${base('battery', ownerId)}/model3d/tuning/rules`, body).then(statusData),

    /** «Скасувати чернетку»: the rule is retired, never deleted. */
    retireTuningRule: (ownerId: number, ruleId: number) =>
        api
            .post<unknown>(`${base('battery', ownerId)}/model3d/tuning/rules/${ruleId}/retire`)
            .then(statusData),

    /** «Показувати на столах: N змін» — the drafts go live, the file is restamped once. */
    publishTuning: (ownerId: number, baseV: string) =>
        api
            .post<unknown>(`${base('battery', ownerId)}/model3d/tuning/publish`, {
                base_v: baseV,
            })
            .then((data) => validate(TuningPublishSchema, statusData(data), 'tuning publish')),

    /**
     * The stage row's save button («Р-25g-c»): all nine layers of one stage. The server stores only the difference from the default; the
     * view reaches the tables with the next publish or confirm.
     */
    putStageView: (ownerId: number, stage: string, layers: StageView) =>
        api
            .put<unknown>(`${base('battery', ownerId)}/model3d/stage-views/${stage}`, { layers })
            .then((data) => validate(StageViewSavedSchema, statusData(data), 'stage view')),

    /** «Підписи шарів» on «Система» («Р-25g-d»): the nine labels, in the viewer's order. */
    getLayerLabels: () =>
        api
            .get<unknown>('/api/v1/catalog/layer-labels')
            .then((data) => validate(z.array(LayerLabelSchema), statusData(data), 'layer labels')),

    /** Rename one layer for the whole plant; `null` is «Повернути типову назву». */
    putLayerLabel: (code: string, labelUk: string | null) =>
        api
            .put<unknown>(`/api/v1/catalog/layer-labels/${code}`, { label_uk: labelUk })
            .then(statusData),

    /** «Правила заводу»: live and withdrawn, newest first, at most `limit`. */
    getPlantRules: (limit: number = PLANT_RULES_LIMIT) =>
        api
            .get<unknown>(`/api/v1/catalog/part-rules?limit=${limit}`)
            .then((data) => validate(z.array(PlantRuleSchema), statusData(data), 'plant rules')),

    /** «Зняти правило»: retired, never deleted — it moves into «Зняті правила». */
    retirePlantRule: (ruleId: number) =>
        api.post<unknown>(`/api/v1/catalog/part-rules/${ruleId}/retire`).then(statusData),

    /** The confirmed models whose file is behind the rules in force — names, never bytes. */
    getLaggingModels: () =>
        api
            .get<unknown>('/api/v1/catalog/models/lagging')
            .then((data) => validate(LaggingModelsSchema, statusData(data), 'lagging models')),

    /**
     * «Оновити всі», one card: the file restamped with the rules in force.
     * Drafts stay drafts; `base_v` other than the version on the tables is the
     * publish's 409 with its sentence.
     */
    refreshModel: (batteryId: number, baseV: string) =>
        api
            .post<unknown>(`${base('battery', batteryId)}/model3d/refresh`, { base_v: baseV })
            .then((data) => validate(ModelRefreshSchema, statusData(data), 'model refresh')),
};
