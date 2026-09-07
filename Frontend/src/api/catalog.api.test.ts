import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
    catalogApi,
    catalogMediaUrl,
    catalogThumbUrl,
    MAX_MODEL_BYTES,
    MODEL_TOO_LARGE,
} from './catalog.api';
import { ApiError } from './client';

vi.mock('./client', async () => {
    const actual = await vi.importActual<typeof import('./client')>('./client');
    return {
        ...actual,
        api: { ...actual.api, upload: vi.fn(), delete: vi.fn() },
    };
});

const { api } = await import('./client');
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
