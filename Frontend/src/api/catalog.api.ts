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

import { api, MAX_UPLOAD_BYTES } from './client';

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
});

export type UploadReport = z.infer<typeof UploadReportSchema>;

/** One checkbox in the viewer: a layer code, its Ukrainian label, its size. */
export const CatalogLayerSchema = z.object({
    code: z.string(),
    label_uk: z.string(),
    node_count: z.number(),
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

/** What the file picker offers for each kind, so two screens cannot disagree. */
export const PHOTO_ACCEPT = 'image/jpeg,image/png,image/webp';
export const MODEL_ACCEPT = '.glb,model/gltf-binary';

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
};
