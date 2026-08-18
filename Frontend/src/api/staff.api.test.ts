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
        // Explicitly null, not omitted: the server reads null as «Працівник»,
        // and the key's presence is what makes that a decision rather than a
        // field the client forgot about.
        expect(payload).toEqual({ name: 'Фрезерувальник', default_role_code: null });
    });

    it('carries the chosen «набір прав» when the director picked one', async () => {
        await staffApi.createSpecialization('Фрезерувальник', 'testers');

        const [, payload] = vi.mocked(api.post).mock.calls[0]!;
        expect(payload).toEqual({ name: 'Фрезерувальник', default_role_code: 'testers' });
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
