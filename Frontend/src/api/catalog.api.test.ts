import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
    catalogApi,
    catalogMediaUrl,
    catalogPendingUrl,
    catalogThumbUrl,
    looksLikeGlb,
    MAX_MODEL_BYTES,
    MAX_MODEL_UPLOAD_BYTES,
    MODEL_TOO_LARGE,
    modelUploadTooLarge,
    NOT_A_GLB,
} from './catalog.api';
import { ApiError } from './client';
import { MODEL_UPLOAD_DEADLINE_MS } from './upload';

vi.mock('./client', async () => {
    const actual = await vi.importActual<typeof import('./client')>('./client');
    return {
        ...actual,
        api: {
            ...actual.api,
            upload: vi.fn(),
            delete: vi.fn(),
            get: vi.fn(),
            post: vi.fn(),
        },
    };
});

vi.mock('./upload', async () => {
    const actual = await vi.importActual<typeof import('./upload')>('./upload');
    return { ...actual, xhrUpload: vi.fn() };
});

const { api } = await import('./client');
const { xhrUpload } = await import('./upload');
const upload = vi.mocked(api.upload);

const ACCEPTED = {
    status: 'ok',
    data: {
        kind: 'model3d',
        v: '06889409f0894d30',
        thumb_v: null,
        byte_size: 4612768,
        report: { triangles: 271088, mesh_nodes: 245 },
        layers: [{ code: 'cells', label_uk: 'Комірки 21700', node_count: 162 }],
    },
};

beforeEach(() => {
    vi.clearAllMocks();
});

describe('catalogMediaUrl', () => {
    it('carries the digest, which is what makes an immutable cache safe', () => {
        expect(catalogMediaUrl('battery', 12, 'model3d', 'abc123')).toBe(
            '/api/v1/catalog/battery/12/model3d?v=abc123',
        );
        expect(catalogMediaUrl('material', 4, 'photo', 'deadbeef', 'thumb')).toBe(
            '/api/v1/catalog/material/4/photo/thumb?v=deadbeef',
        );
    });

    it('answers with nothing at all for a card that has no such file', () => {
        // Undefined rather than a URL, so a request that would 404 is never
        // made and the caller draws its placeholder instead.
        expect(catalogMediaUrl('battery', 12, 'photo', null)).toBeUndefined();
        expect(catalogMediaUrl('battery', 12, 'photo', undefined)).toBeUndefined();
    });

    it('stays relative, so the browser sends the session cookie with it', () => {
        // An absolute base URL would be cross-origin in development, and a
        // cross-origin <img> carries no cookie: every card would be a 401.
        expect(catalogMediaUrl('cell', 3, 'photo', 'v')?.startsWith('/api/')).toBe(true);
    });
});

describe('catalogThumbUrl', () => {
    it('prefers the photograph over the snapshot of the model', () => {
        // A photograph is of the real thing on the real bench; a snapshot is of
        // a model of it.
        const url = catalogThumbUrl('battery', 1, {
            photo: 'aaa',
            model3d: 'bbb',
            model3d_thumb: 'ccc',
        });
        expect(url).toBe('/api/v1/catalog/battery/1/photo/thumb?v=aaa');
    });

    it('falls back to the model snapshot when there is no photograph', () => {
        const url = catalogThumbUrl('battery', 1, {
            photo: null,
            model3d: 'bbb',
            model3d_thumb: 'ccc',
        });
        expect(url).toBe('/api/v1/catalog/battery/1/model3d/thumb?v=ccc');
    });

    it('shows nothing for a model whose snapshot has not been taken yet', () => {
        // The viewer takes the snapshot after its first render, so this is a
        // real state a card sits in and not a missing file.
        expect(
            catalogThumbUrl('battery', 1, { photo: null, model3d: 'bbb', model3d_thumb: null }),
        ).toBeUndefined();
        expect(catalogThumbUrl('battery', 1, null)).toBeUndefined();
    });
});

describe('uploading a model', () => {
    it('caps at the six megabytes the route itself refuses at', () => {
        upload.mockResolvedValueOnce(ACCEPTED);
        void catalogApi.uploadModel('battery', 12, new File(['x'], 'pack.glb'));

        expect(upload).toHaveBeenCalledWith(
            '/api/v1/catalog/battery/12/model3d',
            expect.any(File),
            expect.objectContaining({
                field: 'file',
                maxBytes: MAX_MODEL_BYTES,
                tooLarge: MODEL_TOO_LARGE,
            }),
        );
    });

    it('refuses an oversized file before sending a byte of it', async () => {
        // The REAL client, not the mock: the guard is the thing under test.
        // A director on factory Wi-Fi must learn about a 9 MB export in a
        // second, not after uploading it — and must be told the same sentence
        // the route would have answered with, or they follow the wrong one.
        const { api: realApi } = await vi.importActual<typeof import('./client')>('./client');
        const tooBig = new File([new Uint8Array(MAX_MODEL_BYTES + 1)], 'pack.glb');

        const refusal = await realApi
            .upload('/api/v1/catalog/battery/12/model3d', tooBig, {
                maxBytes: MAX_MODEL_BYTES,
                tooLarge: MODEL_TOO_LARGE,
            })
            .catch((error: unknown) => error);

        expect(refusal).toBeInstanceOf(ApiError);
        expect((refusal as ApiError).status).toBe(413);
        expect((refusal as ApiError).message).toBe(MODEL_TOO_LARGE);
        expect(MODEL_TOO_LARGE).toContain('6 МБ');
        expect(MODEL_TOO_LARGE).toContain('resize 512');
    });

    it('parses the accepted report, so the panel can show what was measured', async () => {
        upload.mockResolvedValueOnce(ACCEPTED);
        const answer = await catalogApi.uploadModel('battery', 12, new File(['x'], 'pack.glb'));

        expect(answer.data.report.triangles).toBe(271088);
        expect(answer.data.layers?.[0]?.label_uk).toBe('Комірки 21700');
    });

    it('lets the server refusal through untouched', async () => {
        const refusal = new ApiError(422, {
            detail: 'Забагато трикутників: 812 000, дозволено 500 000.',
        });
        upload.mockRejectedValueOnce(refusal);

        await expect(
            catalogApi.uploadModel('battery', 12, new File(['x'], 'pack.glb')),
        ).rejects.toBe(refusal);
    });
});

describe('the other three writes', () => {
    it('sends a photograph under the field the route reads', () => {
        upload.mockResolvedValueOnce({ ...ACCEPTED, data: { ...ACCEPTED.data, kind: 'photo' } });
        void catalogApi.uploadPhoto('material', 4, new File(['x'], 'roll.jpg'));

        expect(upload).toHaveBeenCalledWith(
            '/api/v1/catalog/material/4/photo',
            expect.any(File),
            expect.objectContaining({ field: 'file' }),
        );
    });

    it('sends the snapshot as a PUT, because it replaces one field of a row', () => {
        upload.mockResolvedValueOnce(ACCEPTED);
        void catalogApi.uploadModelThumb('battery', 12, new File(['x'], 'shot.webp'));

        expect(upload).toHaveBeenCalledWith(
            '/api/v1/catalog/battery/12/model3d/thumb',
            expect.any(File),
            expect.objectContaining({ field: 'snapshot', method: 'PUT' }),
        );
    });

    it('deletes one kind at a time', () => {
        void catalogApi.deleteMedia('cell', 9, 'photo');
        expect(api.delete).toHaveBeenCalledWith('/api/v1/catalog/cell/9/photo');
    });
});

/** The twelve bytes of a binary glTF header: «glTF», version, total length. */
function glbHeader(version = 2): Uint8Array<ArrayBuffer> {
    return new Uint8Array([0x67, 0x6c, 0x54, 0x46, version, 0, 0, 0, 12, 0, 0, 0]);
}

const NOTHING_WAITS = { job: null, worker_alive: true, live: null };

describe('the big door («Р-25»)', () => {
    it('knows a binary glTF 2.0 header from anything else', async () => {
        expect(await looksLikeGlb(new Blob([glbHeader()]))).toBe(true);
        expect(await looksLikeGlb(new Blob([glbHeader(1)]))).toBe(false);
        expect(await looksLikeGlb(new Blob(['{"asset":{"version":"2.0"}}']))).toBe(false);
        expect(await looksLikeGlb(new Blob(['glTF']))).toBe(false);
    });

    it('refuses a file over 500 MB with the server sentence and sends nothing', async () => {
        const tooBig = new File([glbHeader()], 'export.glb');
        Object.defineProperty(tooBig, 'size', { value: MAX_MODEL_UPLOAD_BYTES + 1 });

        const refusal = await catalogApi
            .uploadPending('battery', 12, tooBig)
            .catch((error: unknown) => error);

        expect(refusal).toBeInstanceOf(ApiError);
        expect((refusal as ApiError).status).toBe(413);
        expect((refusal as ApiError).message).toBe(modelUploadTooLarge(MAX_MODEL_UPLOAD_BYTES + 1));
        expect((refusal as ApiError).message).toBe(
            'Файл 500,0 МБ - більше за 500 МБ. Експортуйте модель без зайвих вузлів або стисніть на ПК (scripts/model-pipeline).',
        );
        expect(xhrUpload).not.toHaveBeenCalled();
    });

    it('refuses a file that is not binary glTF before a byte leaves', async () => {
        // A .gltf renamed to .glb would otherwise ride the Wi-Fi for minutes
        // only to be refused by the header check at the far end.
        const renamed = new File(['{"asset":{"version":"2.0"}}'], 'export.glb');

        const refusal = await catalogApi
            .uploadPending('battery', 12, renamed)
            .catch((error: unknown) => error);

        expect((refusal as ApiError).status).toBe(422);
        expect((refusal as ApiError).message).toBe(NOT_A_GLB);
        expect(xhrUpload).not.toHaveBeenCalled();
    });

    it('sends the raw body as a PUT that names the file', async () => {
        vi.mocked(xhrUpload).mockResolvedValueOnce({ status: 'ok', data: NOTHING_WAITS });
        const file = new File([glbHeader()], 'пак 6S3P.glb');
        const signal = new AbortController().signal;

        const state = await catalogApi.uploadPending('battery', 12, file, { signal });

        expect(xhrUpload).toHaveBeenCalledWith(
            '/api/v1/catalog/battery/12/model3d/pending?name=%D0%BF%D0%B0%D0%BA%206S3P.glb',
            file,
            expect.objectContaining({
                method: 'PUT',
                contentType: 'model/gltf-binary',
                signal,
                timeoutMs: MODEL_UPLOAD_DEADLINE_MS,
            }),
        );
        expect(state).toEqual(NOTHING_WAITS);
    });

    it('reads the pending state off the envelope', async () => {
        vi.mocked(api.get).mockResolvedValueOnce({ status: 'ok', data: NOTHING_WAITS });

        await expect(catalogApi.getPending('cell', 3)).resolves.toEqual(NOTHING_WAITS);
        expect(api.get).toHaveBeenCalledWith('/api/v1/catalog/cell/3/model3d/pending');
    });

    it('confirms and deletes on the job routes, never on the live file', () => {
        vi.mocked(api.post).mockResolvedValueOnce(ACCEPTED);
        void catalogApi.confirmPending('battery', 12);
        void catalogApi.deletePending('battery', 12);

        expect(api.post).toHaveBeenCalledWith('/api/v1/catalog/battery/12/model3d/pending/confirm');
        expect(api.delete).toHaveBeenCalledWith('/api/v1/catalog/battery/12/model3d/pending');
    });

    it('previews a ready job on its own route, behind its digest', () => {
        expect(catalogPendingUrl('material', 4, 'abc')).toBe(
            '/api/v1/catalog/material/4/model3d/pending/file?v=abc',
        );
    });
});

describe('the tuning routes («Р-25g-b»)', () => {
    it('confirms a processed model with its drafts and the version it was tuned on', async () => {
        vi.mocked(api.post).mockResolvedValueOnce({
            status: 'ok',
            data: { v: 'new', published: 3 },
        });

        await expect(catalogApi.confirmPendingWithDrafts(12, 'v1')).resolves.toEqual({
            v: 'new',
            published: 3,
        });
        expect(api.post).toHaveBeenCalledWith(
            '/api/v1/catalog/battery/12/model3d/pending/confirm',
            { with_drafts: true, base_v: 'v1' },
        );
    });

    it('reads the state of the subject asked for, off the envelope', async () => {
        vi.mocked(api.get).mockResolvedValueOnce({ status: 'ok', data: { subject: 'pending' } });

        // The shape is reported, not refused: a drifted field must not blank the screen.
        await expect(catalogApi.getTuning(12, 'pending')).resolves.toMatchObject({
            subject: 'pending',
        });
        expect(api.get).toHaveBeenCalledWith(
            '/api/v1/catalog/battery/12/model3d/tuning?subject=pending',
        );
    });

    it('publishes the drafts against the version on the tables, and retires one by id', async () => {
        vi.mocked(api.post).mockResolvedValueOnce({
            status: 'ok',
            data: { v: 'v2', changed: true, published: 2, thumb_reset: true },
        });

        await expect(catalogApi.publishTuning(12, 'v1')).resolves.toMatchObject({
            thumb_reset: true,
        });
        expect(api.post).toHaveBeenCalledWith('/api/v1/catalog/battery/12/model3d/tuning/publish', {
            base_v: 'v1',
        });

        vi.mocked(api.post).mockResolvedValueOnce({ status: 'ok', data: { id: 7 } });
        await catalogApi.retireTuningRule(12, 7);
        expect(api.post).toHaveBeenLastCalledWith(
            '/api/v1/catalog/battery/12/model3d/tuning/rules/7/retire',
        );
    });
});
