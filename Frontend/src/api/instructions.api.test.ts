import { beforeEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/api/client';

import {
    formatMediaSize,
    instructionMediaUrl,
    instructionsApi,
    instructionThumbUrl,
    InstructionSchema,
    InstructionSummarySchema,
    MAX_MEDIA_BYTES,
    MEDIA_TOO_LARGE,
} from './instructions.api';
import { instructionKeys } from './queryKeys';

vi.mock('@/api/client', () => ({
    api: {
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
        delete: vi.fn(),
        upload: vi.fn(),
    },
}));

vi.mock('@sentry/react', () => ({ captureMessage: vi.fn() }));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const put = vi.mocked(api.put);
const upload = vi.mocked(api.upload);

const MEDIA = {
    id: 5,
    instruction_id: 1,
    kind: 'video' as const,
    content_type: 'video/mp4',
    filename: 'weld.mp4',
    bytes: 4_613_734,
    sha256: 'a'.repeat(64),
    has_thumb: true,
    display_order: 1,
    created_at: '2026-09-11T08:00:00+00:00',
};

// Exactly what `instruction_service._instruction_dict` answers.
const ROW = {
    id: 1,
    title: 'Зварювання стрічки',
    kind: 'process' as const,
    spec_code: 'welder',
    battery_id: 12,
    display_order: 3,
    is_published: true,
    created_at: '2026-09-11T08:00:00+00:00',
    updated_at: '2026-09-11T08:00:00+00:00',
    media: [MEDIA],
};

beforeEach(() => vi.clearAllMocks());

describe('schemas', () => {
    it('accept the list row and the single instruction the service writes', () => {
        expect(InstructionSummarySchema.safeParse(ROW).success).toBe(true);
        expect(InstructionSchema.safeParse({ ...ROW, body_md: '# Текст' }).success).toBe(true);
    });

    it('refuse a kind the server does not have', () => {
        expect(InstructionSummarySchema.safeParse({ ...ROW, kind: 'misc' }).success).toBe(false);
    });
});

describe('instructionsApi', () => {
    it('lists without a query string when no filter is given', async () => {
        get.mockResolvedValue({ status: 'success', data: [ROW] });

        const rows = await instructionsApi.list();

        expect(get).toHaveBeenCalledWith('/api/v1/instructions', undefined);
        expect(rows[0]?.title).toBe('Зварювання стрічки');
    });

    it('sends only the filters that were given', async () => {
        get.mockResolvedValue({ status: 'success', data: [] });

        await instructionsApi.list({ battery_id: 12, spec_code: '' });

        expect(get).toHaveBeenCalledWith('/api/v1/instructions', {
            params: { battery_id: 12 },
        });
    });

    it('reorders one list with one PUT to /order', async () => {
        put.mockResolvedValue({ status: 'success' });

        await instructionsApi.reorder([3, 1, 2]);

        expect(put).toHaveBeenCalledTimes(1);
        expect(put).toHaveBeenCalledWith('/api/v1/instructions/order', { ordered_ids: [3, 1, 2] });
    });

    it('creates with the whole body and returns the instruction', async () => {
        post.mockResolvedValue({ status: 'success', data: { ...ROW, body_md: '' } });

        const created = await instructionsApi.create({
            title: 'Зварювання стрічки',
            body_md: '',
            kind: 'process',
            spec_code: 'welder',
            battery_id: null,
            is_published: false,
        });

        expect(post).toHaveBeenCalledWith('/api/v1/instructions', expect.any(Object));
        expect(created.id).toBe(1);
    });

    it('uploads to the one path nginx lets carry 60m, with the server ceiling', async () => {
        upload.mockResolvedValue({ status: 'success', data: MEDIA });
        const file = new File(['x'], 'weld.mp4', { type: 'video/mp4' });

        await instructionsApi.uploadMedia(1, file);

        expect(upload).toHaveBeenCalledWith('/api/v1/instructions/1/media', file, {
            field: 'file',
            maxBytes: MAX_MEDIA_BYTES,
            tooLarge: MEDIA_TOO_LARGE,
        });
    });
});

describe('media URLs', () => {
    it('are relative, so the cookie and img-src self carry them', () => {
        expect(instructionMediaUrl(MEDIA)).toBe(`/api/v1/instructions/media/5?v=${'a'.repeat(16)}`);
        expect(instructionThumbUrl(MEDIA)).toBe(
            `/api/v1/instructions/media/5/thumb?v=${'a'.repeat(16)}`,
        );
    });

    it('give no thumbnail for a file that has none', () => {
        expect(instructionThumbUrl({ ...MEDIA, has_thumb: false })).toBeUndefined();
    });
});

describe('formatMediaSize', () => {
    it('writes a size the way the server does', () => {
        expect(formatMediaSize(4_613_734)).toBe('4,4 МБ');
        expect(formatMediaSize(76_966_502)).toBe('73,4 МБ');
        expect(formatMediaSize(524_288)).toBe('512 КБ');
        expect(formatMediaSize(10)).toBe('1 КБ');
    });
});

describe('instructionKeys', () => {
    it('keeps every key under one prefix and the filters in the list key', () => {
        expect(instructionKeys.all).toEqual(['instructions']);
        expect(instructionKeys.list()).toEqual(['instructions', 'list', {}]);
        expect(instructionKeys.list({ battery_id: 12 })).toEqual([
            'instructions',
            'list',
            { battery_id: 12 },
        ]);
        expect(instructionKeys.one(7)).toEqual(['instructions', 'one', 7]);
    });
});
