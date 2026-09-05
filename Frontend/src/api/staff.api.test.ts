import { beforeEach, describe, expect, it, vi } from 'vitest';

import { postOptions, staffApi } from './staff.api';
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

describe('getSpecializations', () => {
    it("keeps the reader's own rank beside the posts", async () => {
        vi.mocked(api.get).mockResolvedValue({
            status: 'success',
            data: [{ value: 'director', label: 'Директор', default_role_rank: 6 }],
            viewer_rank: 4,
        });

        const directory = await staffApi.getSpecializations();

        expect(directory.posts).toHaveLength(1);
        expect(directory.viewerRank).toBe(4);
    });

    it('leaves the rank undefined when the server did not send one', async () => {
        // The rank is what the greying below is decided from, so «missing» has
        // to stay distinguishable from rank 0 — an older backend must leave
        // every post pickable, not grey the whole list out.
        vi.mocked(api.get).mockResolvedValue({
            status: 'success',
            data: [{ value: 'solderer', label: 'Паяльщик' }],
        });

        const directory = await staffApi.getSpecializations();

        expect(directory.viewerRank).toBeUndefined();
    });
});

/**
 * The one place four «Посада» dropdowns ask whether an option is pickable.
 * The screens each prove their own wiring; this proves the rule.
 */
describe('postOptions', () => {
    const posts = [
        { value: 'solderer', label: 'Паяльщик', default_role_rank: 0 },
        { value: 'shift_supervisor', label: 'Керівник зміни', default_role_rank: 5 },
        { value: 'director', label: 'Директор', default_role_rank: 6 },
    ];
    const labelOf = (options: ReturnType<typeof postOptions>, value: string) =>
        options.find((o) => o.value === value)!;

    it('lets full authority hand out its own rank but not register onto it', () => {
        const assign = postOptions({ posts, viewerRank: 6 }, 'assign');
        const register = postOptions({ posts, viewerRank: 6 }, 'register');

        expect(labelOf(assign, 'director').disabled).toBeUndefined();
        expect(labelOf(register, 'director')).toEqual({
            value: 'director',
            label: 'Директор (права рівні вашим або вищі)',
            disabled: true,
        });
        // Rank 5 is strictly below him and stays pickable on both.
        expect(labelOf(register, 'shift_supervisor').disabled).toBeUndefined();
    });

    it('greys everything above a foreman and nothing below him', () => {
        const options = postOptions({ posts, viewerRank: 3 }, 'assign');

        expect(labelOf(options, 'director').label).toBe('Директор (вище за ваші права)');
        expect(labelOf(options, 'shift_supervisor').disabled).toBe(true);
        expect(labelOf(options, 'solderer')).toEqual({ value: 'solderer', label: 'Паяльщик' });
    });

    it('says nothing when either rank is missing', () => {
        // No reader rank at all, and a post whose bundle rank did not travel:
        // both are «let the server answer», never «refuse it here».
        const noReader = postOptions({ posts }, 'assign');
        const noPost = postOptions(
            { posts: [{ value: 'director', label: 'Директор' }], viewerRank: 0 },
            'register',
        );

        expect(noReader.every((o) => o.disabled === undefined)).toBe(true);
        expect(noPost[0]!.disabled).toBeUndefined();
    });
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
    it('posts the name and nothing else — a new post starts at the base', async () => {
        await staffApi.createSpecialization('Фрезерувальник');

        const [url, payload] = vi.mocked(api.post).mock.calls[0]!;
        expect(url).toBe('/api/v1/admin/specializations');
        // No rights field on purpose (D1): the server clones «Працівник» for
        // every new post, and raising it is a separate MANAGE_SYSTEM act in
        // the post's own rights dialog.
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
