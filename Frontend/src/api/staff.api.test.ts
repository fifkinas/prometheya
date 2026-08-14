import { beforeEach, describe, expect, it, vi } from 'vitest';

import { staffApi } from './staff.api';
import { api } from './client';

vi.mock('./client', () => ({
    api: {
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
    },
}));

vi.mock('@sentry/react', () => ({ captureMessage: vi.fn() }));

beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(console, 'error').mockImplementation(() => {});
});

describe('getSpecializationDictionary', () => {
    it('returns the rows that match the schema, retired ones included', async () => {
        vi.mocked(api.get).mockResolvedValue({
            status: 'success',
            data: [
                { id: 1, value: 'solderer', label: 'Паяльщик', is_retired: false },
                { id: 2, value: 'мотальник', label: 'мотальник', is_retired: true },
            ],
        });

        const rows = await staffApi.getSpecializationDictionary();

        expect(rows).toHaveLength(2);
        expect(rows[1]!.is_retired).toBe(true);
    });

    it('returns an empty list rather than throwing on contract drift', async () => {
        vi.mocked(api.get).mockResolvedValue({ status: 'success', data: null });
        await expect(staffApi.getSpecializationDictionary()).resolves.toEqual([]);
    });
});

describe('createSpecialization', () => {
    it('posts the name the director typed', async () => {
        await staffApi.createSpecialization('Фрезерувальник');

        const [url, payload] = vi.mocked(api.post).mock.calls[0]!;
        expect(url).toBe('/api/v1/admin/specializations');
        expect(payload).toEqual({ name: 'Фрезерувальник' });
    });
});

describe('setSpecializationRetired', () => {
    it('hits the route for that exact id with the retirement flag', async () => {
        await staffApi.setSpecializationRetired(7, true);

        const [url, payload] = vi.mocked(api.put).mock.calls[0]!;
        expect(url).toContain('/specializations/7');
        expect(payload).toEqual({ is_retired: true });
    });
});
