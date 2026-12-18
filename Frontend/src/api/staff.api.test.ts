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

/**
 * «БХ-1»: the two grouped pickers and the office key. The headings and the
 * note come from the server; this proves the order and the greying.
 */
describe('postOptions, grouped, with the office key', () => {
    const headings = [
        { key: 'solderer', label: 'Паяльщики' },
        { key: 'welder', label: 'Зварники' },
        { key: 'handyman', label: 'Різноробочі' },
        { key: 'feeder', label: 'Фідери' },
        { key: 'trainee', label: 'Стажери' },
        { key: 'management', label: 'Керівництво' },
        { key: 'office', label: 'Інше' },
        { key: 'none', label: 'Без групи' },
    ];
    // In the drag-order, which is not the heading order.
    const posts = [
        { value: 'director', label: 'Директор', default_role_rank: 6, heading: 'management' },
        {
            value: 'accountant',
            label: 'Бухгалтер',
            default_role_rank: 4,
            heading: 'office',
            office: true,
        },
        { value: 'packer', label: 'Пакувальник', default_role_rank: 0, heading: 'none' },
        { value: 'welder', label: 'Зварник', default_role_rank: 0, heading: 'welder' },
        { value: 'trainee', label: 'Стажер', default_role_rank: 0, heading: 'trainee' },
        { value: 'solderer', label: 'Паяльщик', default_role_rank: 0, heading: 'solderer' },
        {
            value: 'order_clerk',
            label: 'Менеджер замовлень заводу',
            default_role_rank: 0,
            heading: 'office',
            office: true,
        },
        {
            value: 'order_manager',
            label: 'Менеджер замовлень',
            default_role_rank: 0,
            heading: 'office',
            office: false,
        },
        { value: 'mystery', label: 'Невідома', default_role_rank: 0, heading: 'nowhere' },
    ];
    const note = 'призначає керівник зміни або груп-лідер';

    it('files the posts under the headings in their order, ungrouped last', () => {
        const options = postOptions(
            { posts, viewerRank: 6, headings, assignsOffice: true },
            'assign',
        );

        expect(options.map((o) => o.group)).toEqual([
            'Паяльщики',
            'Зварники',
            'Стажери',
            'Керівництво',
            'Інше',
            'Інше',
            'Інше',
            'Без групи',
            'Без групи',
        ]);
        // The drag-order holds inside a heading.
        expect(options.filter((o) => o.group === 'Інше').map((o) => o.value)).toEqual([
            'accountant',
            'order_clerk',
            'order_manager',
        ]);
    });

    it('greys the office posts with the reason for a reader without the key', () => {
        const options = postOptions(
            { posts, viewerRank: 4, headings, assignsOffice: false, officeNote: note },
            'register',
        );
        const accountant = options.find((o) => o.value === 'accountant')!;

        expect(accountant).toMatchObject({
            label: `Бухгалтер (${note})`,
            disabled: true,
            group: 'Інше',
        });
        expect(options.find((o) => o.value === 'order_clerk')!.disabled).toBe(true);
        // The partner's post is the other key's and stays as it was.
        expect(options.find((o) => o.value === 'order_manager')!.disabled).toBeUndefined();
        expect(options.find((o) => o.value === 'welder')!.disabled).toBeUndefined();
    });

    it("lifts the ladder for an office post up to the key holder's own rank", () => {
        // The rank-4 group leader: «Бухгалтер» is his own rank, which the
        // register rule alone would refuse; «Директор» stays out of reach.
        const options = postOptions(
            { posts, viewerRank: 4, headings, assignsOffice: true, officeNote: note },
            'register',
        );

        expect(options.find((o) => o.value === 'accountant')!.disabled).toBeUndefined();
        expect(options.find((o) => o.value === 'director')!.disabled).toBe(true);
    });

    it('stays one flat list when the server sends no headings', () => {
        const options = postOptions({ posts: posts.slice(0, 2), viewerRank: 6 }, 'assign');

        expect(options.map((o) => o.value)).toEqual(['director', 'accountant']);
        expect(options.every((o) => o.group === undefined)).toBe(true);
    });

    it('reads the headings, the key and the note off the payload', async () => {
        vi.mocked(api.get).mockResolvedValue({
            status: 'success',
            data: [
                {
                    value: 'accountant',
                    label: 'Бухгалтер',
                    default_role_rank: 4,
                    group_code: 'office',
                    heading: 'office',
                    office: true,
                },
            ],
            viewer_rank: 4,
            headings,
            assigns_office: false,
            office_note: note,
        });

        const directory = await staffApi.getSpecializations();

        expect(directory.headings).toHaveLength(8);
        expect(directory.assignsOffice).toBe(false);
        expect(directory.officeNote).toBe(note);
        expect(directory.posts[0]!.office).toBe(true);
    });
});

describe('postOptions, «Ж-13»: a reader without the key sees the plain posts', () => {
    const headings = [
        { key: 'solderer', label: 'Паяльщики' },
        { key: 'welder', label: 'Зварники' },
        { key: 'management', label: 'Керівництво' },
        { key: 'office', label: 'Інше' },
    ];
    const posts = [
        {
            value: 'solderer',
            label: 'Паяльщик',
            default_role_rank: 0,
            heading: 'solderer',
            assignable: true,
        },
        {
            value: 'senior_welder',
            label: 'Старший зварник',
            default_role_rank: 1,
            heading: 'welder',
            assignable: false,
        },
        {
            value: 'welder',
            label: 'Зварник',
            default_role_rank: 0,
            heading: 'welder',
            assignable: true,
        },
        {
            value: 'accountant',
            label: 'Бухгалтер',
            default_role_rank: 4,
            heading: 'office',
            office: true,
            assignable: false,
        },
        {
            value: 'director',
            label: 'Директор',
            default_role_rank: 6,
            heading: 'management',
            assignable: false,
        },
    ];
    const presentPostNote = 'змінює керівник зміни, груп-лідер, директор або програміст';
    const withoutKey = {
        posts,
        viewerRank: 4,
        headings,
        assignsOffice: false,
        officeNote: 'призначає керівник зміни або груп-лідер',
        presentPostNote,
    };

    it('drops every post she cannot give from the registration list', () => {
        const options = postOptions(withoutKey, 'register');

        expect(options.map((o) => o.value)).toEqual(['solderer', 'welder']);
        expect(options.every((o) => o.disabled === undefined)).toBe(true);
    });

    it("keeps the person's present post as a disabled row that says who changes it", () => {
        const options = postOptions(withoutKey, 'assign', 'senior_welder');

        expect(options.map((o) => o.value)).toEqual(['solderer', 'senior_welder', 'welder']);
        expect(options.find((o) => o.value === 'senior_welder')).toMatchObject({
            label: `Старший зварник (${presentPostNote})`,
            disabled: true,
            group: 'Зварники',
        });
    });

    it('keeps the greyed rows and their reasons for a holder of the key', () => {
        const options = postOptions({ ...withoutKey, assignsOffice: true }, 'assign');

        expect(options.map((o) => o.value)).toEqual([
            'solderer',
            'senior_welder',
            'welder',
            'director',
            'accountant',
        ]);
        expect(options.find((o) => o.value === 'senior_welder')!.disabled).toBeUndefined();
        expect(options.find((o) => o.value === 'director')).toMatchObject({
            label: 'Директор (вище за ваші права)',
            disabled: true,
        });
    });

    it('leaves the list alone when the server sent no flag', () => {
        const bare = posts.map((post) => ({ ...post, assignable: undefined }));
        const options = postOptions({ ...withoutKey, posts: bare }, 'assign');

        expect(options.map((o) => o.value)).toContain('senior_welder');
    });

    it('reads the flag and the note off the payload', async () => {
        vi.mocked(api.get).mockResolvedValue({
            status: 'success',
            data: [{ value: 'welder', label: 'Зварник', assignable: true }],
            assigns_office: false,
            present_post_note: presentPostNote,
        });

        const directory = await staffApi.getSpecializations();

        expect(directory.posts[0]!.assignable).toBe(true);
        expect(directory.presentPostNote).toBe(presentPostNote);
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
