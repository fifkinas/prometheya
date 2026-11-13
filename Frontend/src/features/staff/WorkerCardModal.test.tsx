import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import WorkerCardModal from './WorkerCardModal';
import { adminApi, type StaffMember } from '@/api/admin.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getWorkerContacts: vi.fn(),
        // «Змінити посаду?» names the exceptions from the rights payload.
        getWorkerRights: vi.fn(),
        updateWorkerProfile: vi.fn(),
        uploadWorkerPhoto: vi.fn(),
        deleteWorkerPhoto: vi.fn(),
    },
}));
vi.mock('@/api/foreman.api', () => ({
    foremanApi: { archiveWorker: vi.fn() },
}));
// Spread rather than replaced: `postOptions` ships from this module too, and
// the card's «Посада» dropdown is built with it.
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return { ...actual, staffApi: { getSpecializations: vi.fn() } };
});

const worker = {
    id: 7,
    full_name: 'Тестовий Працівник',
    unique_code: '007',
    specialization: 'solderer',
    system_role: 'worker',
    is_hidden: false,
    is_hidden_from_status: false,
} as StaffMember;

const onClose = vi.fn();

/**
 * A date the calendar cannot overtake.
 *
 * «Дата виходу» is drawn only for somebody who has not started yet, so a
 * literal future date in a test stops being one and takes the field away with
 * it — this pair was written as 01.09 and 15.09, and two tests broke on
 * 02.09.2026 for the date rather than for the code.
 */
const inDays = (n: number) => {
    const day = new Date();
    day.setDate(day.getDate() + n);
    return day.toISOString().slice(0, 10);
};
const STARTS_SOON = inDays(30);
const STARTS_LATER = inDays(44);

function renderCard(
    subject: StaffMember = worker,
    highlightFields?: string[],
    canArchive?: boolean,
    canReadRights?: boolean,
) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(
        <WorkerCardModal
            worker={subject}
            onClose={onClose}
            {...(highlightFields ? { highlightFields } : {})}
            {...(canArchive !== undefined ? { canArchive } : {})}
            {...(canReadRights !== undefined ? { canReadRights } : {})}
        />,
        { wrapper },
    );
}

/** Wait for the contacts request to land, so the fields stop being disabled. */
async function contactsLoaded() {
    await waitFor(() => expect(screen.getByLabelText('Телефон')).not.toBeDisabled());
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(staffApi.getSpecializations).mockResolvedValue({
        posts: [
            { value: 'solderer', label: 'Паяльник' },
            { value: 'welder', label: 'Зварювальник' },
        ],
    });
    vi.mocked(adminApi.getWorkerContacts).mockResolvedValue({
        phone: '+380501112233',
        email: 'old@example.com',
    });
    vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
    vi.mocked(adminApi.uploadWorkerPhoto).mockResolvedValue({
        version: 1,
        bg_removed: true,
        crop: { x: 0, y: 0, size: 100 },
    });
    vi.mocked(adminApi.deleteWorkerPhoto).mockResolvedValue({ status: 'success' });
});

describe('WorkerCardModal', () => {
    it('shows the stored contacts and sends the edited ones', async () => {
        renderCard();
        await contactsLoaded();

        expect(screen.getByLabelText('Телефон')).toHaveValue('+380501112233');
        expect(screen.getByLabelText('Пошта')).toHaveValue('old@example.com');
        expect(screen.getByLabelText('Табельний номер')).toHaveValue('007');

        await userEvent.clear(screen.getByLabelText('Табельний номер'));
        await userEvent.type(screen.getByLabelText('Табельний номер'), '042');
        await userEvent.clear(screen.getByLabelText('Пошта'));
        await userEvent.type(screen.getByLabelText('Пошта'), 'NEW@Example.com');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(7, {
            specialization: 'solderer',
            unique_code: '042',
            // Lower-cased before it leaves: the column is case-sensitive, so
            // «NEW@…» and «new@…» would be two accounts on one mailbox.
            email: 'new@example.com',
        });
    });

    it('leaves an untouched contact out of the payload', async () => {
        renderCard();
        await contactsLoaded();

        await userEvent.clear(screen.getByLabelText('Табельний номер'));
        await userEvent.type(screen.getByLabelText('Табельний номер'), '042');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1] ?? {};
        // Absent, not null: the server reads model_fields_set, and a null here
        // would wipe a phone number nobody asked it to touch.
        expect(payload).not.toHaveProperty('phone');
        expect(payload).not.toHaveProperty('email');
    });

    it('sends an emptied contact as null', async () => {
        renderCard();
        await contactsLoaded();

        await userEvent.clear(screen.getByLabelText('Телефон'));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1] ?? {};
        expect(payload).toMatchObject({ phone: null });
    });

    it('does not offer a start date to somebody who already works here', async () => {
        // Since 27.08.2026 a future hire waits IN the archive until the morning
        // the date names, so «дата виходу» is a property of somebody who has
        // not arrived. On everybody else the field was a dated question with no
        // answer, sitting on every card in the plant (the owner, 27.08.2026).
        renderCard();
        await contactsLoaded();

        expect(screen.queryByLabelText('Дата виходу')).not.toBeInTheDocument();
    });

    it('moves a start date that has not arrived yet', async () => {
        renderCard({ ...worker, starts_on: STARTS_SOON });
        await contactsLoaded();

        await userEvent.clear(screen.getByLabelText('Дата виходу'));
        await userEvent.type(screen.getByLabelText('Дата виходу'), STARTS_LATER);
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            starts_on: STARTS_LATER,
        });
    });

    it('offers the stored start date back for cancelling', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockClear();
        renderCard({ ...worker, starts_on: STARTS_SOON });
        await contactsLoaded();

        expect(screen.getByLabelText('Дата виходу')).toHaveValue(STARTS_SOON);
        await userEvent.clear(screen.getByLabelText('Дата виходу'));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        // null, not an omitted key: «вже працює» is an answer.
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            starts_on: null,
        });
    });

    it('keeps the save button inert until something changes', async () => {
        renderCard();
        await contactsLoaded();

        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeDisabled();
        // Replaced rather than appended: the stored number is already nine
        // digits long, and a tenth is a typo the field names instead of a
        // change it offers to save.
        await userEvent.clear(screen.getByLabelText('Телефон'));
        await userEvent.type(screen.getByLabelText('Телефон'), '0509998877');
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeEnabled();
    });

    it('shows whose number it is when the server refuses one', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockRejectedValue(
            new Error('Цей номер телефону вже використовує: Іван Петренко'),
        );
        renderCard();
        await contactsLoaded();

        await userEvent.clear(screen.getByLabelText('Телефон'));
        await userEvent.type(screen.getByLabelText('Телефон'), '0509998877');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Цей номер телефону вже використовує: Іван Петренко',
        );
        expect(onClose).not.toHaveBeenCalled();
    });
});

/**
 * The face on the card.
 *
 * The picture is NOT part of «Зберегти»: it is stored the moment it is chosen,
 * because a photograph and a payroll number have nothing to do with each other
 * and a half-filled form must not hold a face hostage.
 */
describe('WorkerCardModal and the photograph', () => {
    const aPhotograph = () => new File([new Uint8Array(8)], 'face.png', { type: 'image/png' });
    const withPhoto = { ...worker, photo_version: 2 } as StaffMember;
    // The modal renders through a portal, so nothing lands in render()'s own
    // container — the document is the only place to look.
    const face = () => document.body.querySelector('img');

    it('draws initials for somebody who has no photograph', async () => {
        renderCard();
        await contactsLoaded();

        expect(face()).toBeNull();
        expect(screen.getByText('ТП')).toBeInTheDocument();
        // Nothing to take off, so nothing offers to.
        expect(screen.queryByRole('button', { name: /Видалити фото/ })).not.toBeInTheDocument();
    });

    it('asks the stored photograph for the version the roster knows about', async () => {
        renderCard(withPhoto);
        await contactsLoaded();

        expect(face()).toHaveAttribute('src', '/api/v1/workers/7/photo?size=full&v=2');
    });

    it('uploads a chosen file at once and shows the new face without a refetch', async () => {
        vi.mocked(adminApi.uploadWorkerPhoto).mockResolvedValue({
            version: 3,
            bg_removed: true,
            crop: { x: 0, y: 0, size: 100 },
        });
        renderCard(withPhoto);
        await contactsLoaded();

        await userEvent.upload(screen.getByLabelText('Фото працівника'), aPhotograph());

        await waitFor(() => expect(adminApi.uploadWorkerPhoto).toHaveBeenCalledTimes(1));
        // v=3, straight away: the roster this card was opened from refetches on
        // its own schedule, and a face appearing two minutes late reads as an
        // upload that failed.
        await waitFor(() =>
            expect(face()).toHaveAttribute('src', '/api/v1/workers/7/photo?size=full&v=3'),
        );
        expect(adminApi.updateWorkerProfile).not.toHaveBeenCalled();
    });

    it('asks before taking a photograph off, and does nothing when refused', async () => {
        renderCard(withPhoto);
        await contactsLoaded();

        await userEvent.click(screen.getByRole('button', { name: /Видалити фото/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(adminApi.deleteWorkerPhoto).not.toHaveBeenCalled();
        expect(face()).not.toBeNull();
    });

    it('puts the initials back once the photograph is deleted', async () => {
        renderCard(withPhoto);
        await contactsLoaded();

        await userEvent.click(screen.getByRole('button', { name: /Видалити фото/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Так, видалити' }));

        await waitFor(() => expect(adminApi.deleteWorkerPhoto).toHaveBeenCalledWith(7));
        await waitFor(() => expect(face()).toBeNull());
        expect(screen.getByText('ТП')).toBeInTheDocument();
    });

    it('reports a refused upload without pretending the card was saved', async () => {
        vi.mocked(adminApi.uploadWorkerPhoto).mockRejectedValue(
            new Error('Файл завеликий — оберіть фото до 10 МБ'),
        );
        renderCard(withPhoto);
        await contactsLoaded();

        await userEvent.upload(screen.getByLabelText('Фото працівника'), aPhotograph());

        expect(await screen.findByRole('alert')).toHaveTextContent('Файл завеликий');
        expect(onClose).not.toHaveBeenCalled();
    });
});

/**
 * Since D1 the post carries the base rights, so moving a person onto another
 * post is a rights event: the server applies the new post's base and ends
 * their sessions. The card asks BEFORE the save — after it there would be
 * nothing left to decline — and since «К-N6» the question is a choice: the
 * post's rights (the default) or the person's exceptions kept, each named.
 */
describe('WorkerCardModal post change and the rights that come with it', () => {
    /** Change the post and press «Зберегти» — the act the question guards. */
    async function changePost(canReadRights?: boolean) {
        renderCard(worker, undefined, undefined, canReadRights);
        await contactsLoaded();
        await userEvent.selectOptions(screen.getByLabelText('Посада'), 'welder');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));
    }

    const reset = (removed: number, kept: number) => ({
        status: 'success',
        data: {
            rights_reset: {
                old_role: 'post_1',
                new_role: 'post_2',
                new_role_label: 'Зварювальник',
                removed_overrides: removed,
                kept_overrides: kept,
            },
        },
    });

    it('asks before the save, naming the person and both answers', async () => {
        await changePost();

        expect(await screen.findByText('Змінити посаду?')).toBeInTheDocument();
        expect(screen.getByText(/Тестовий Працівник: .+ → .+\./)).toBeInTheDocument();
        // Nothing was sent yet: the question comes first.
        expect(adminApi.updateWorkerProfile).not.toHaveBeenCalled();
        // A viewer without assign_roles is not sent for a list the server
        // would refuse; both answers still stand.
        expect(adminApi.getWorkerRights).not.toHaveBeenCalled();
        expect(
            screen.getByRole('button', { name: 'Залишити персональні винятки' }),
        ).toBeInTheDocument();
    });

    it('applies the post’s rights on the default answer and reports the wipe', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue(reset(2, 0));

        await changePost();
        await userEvent.click(
            await screen.findByRole('button', { name: 'Застосувати права посади' }),
        );

        await waitFor(() =>
            expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(
                7,
                expect.objectContaining({ specialization: 'welder' }),
            ),
        );
        // The default answer is an absent key, never an explicit false.
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).not.toHaveProperty(
            'keep_overrides',
        );
        // The toast names the base and how many personal exceptions went.
        expect(
            await screen.findByText('Застосовано права посади: Зварювальник, знято винятків: 2'),
        ).toBeInTheDocument();
        await waitFor(() => expect(onClose).toHaveBeenCalled());
    });

    it('names each right that would go, and keeps them on the second answer', async () => {
        const rights: Awaited<ReturnType<typeof adminApi.getWorkerRights>> = {
            worker_id: 7,
            full_name: 'Тестовий Працівник',
            role_label: 'Паяльник',
            long_session: false,
            base: [],
            granted: ['access_control_panel'],
            revoked: [],
            effective: ['access_control_panel'],
            locked: [],
            editable: true,
            refusal: null,
            all_permissions: [
                { code: 'access_control_panel', label: 'Доступ до панелі керування' },
            ],
            viewer_permissions: [],
        };
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(rights);
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue(reset(0, 1));

        await changePost(true);

        const list = await screen.findByRole('list', { name: 'Персональні винятки' });
        expect(list).toHaveTextContent('Доступ до панелі керування');
        expect(list).toHaveTextContent('змінено вручну');
        expect(adminApi.getWorkerRights).toHaveBeenCalledWith(7);

        await userEvent.click(screen.getByRole('button', { name: 'Залишити персональні винятки' }));

        await waitFor(() =>
            expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(
                7,
                expect.objectContaining({ specialization: 'welder', keep_overrides: true }),
            ),
        );
        expect(
            await screen.findByText('Посада змінена: персональні винятки збережено (1)'),
        ).toBeInTheDocument();
    });

    it('sends nothing at all when the answer is no', async () => {
        await changePost();
        await userEvent.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(adminApi.updateWorkerProfile).not.toHaveBeenCalled();
        expect(onClose).not.toHaveBeenCalled();
    });

    it('asks nothing on a save that leaves the post alone', async () => {
        renderCard();
        await contactsLoaded();
        await userEvent.clear(screen.getByLabelText('Табельний номер'));
        await userEvent.type(screen.getByLabelText('Табельний номер'), '042');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(screen.queryByText('Змінити посаду?')).not.toBeInTheDocument();
    });
});

/**
 * «Довідник посад» has held «Директор» and «Керівник зміни» since «Ж-1b», and a
 * post hands out a bundle of its own — so two rows of this dropdown are a
 * promotion to rank 6 and rank 5. HR opens this card all day and stands at rank
 * 4: without the greying she picks one, fills the card in, presses «Зберегти»
 * and is answered 403 by `role_grant_refusal`, which is precisely the refusal
 * this batch exists to stop.
 */
describe('WorkerCardModal post field and the grant ladder', () => {
    const ORG_CHART = [
        { value: 'solderer', label: 'Паяльник', default_role_code: 'post_1', default_role_rank: 0 },
        { value: 'director', label: 'Директор', default_role_code: 'post_2', default_role_rank: 6 },
        {
            value: 'shift_supervisor',
            label: 'Керівник зміни',
            default_role_code: 'post_3',
            default_role_rank: 5,
        },
    ];

    it('greys both management posts for the HR manager, and says why', async () => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: ORG_CHART,
            viewerRank: 4,
        });
        renderCard();

        expect(
            await screen.findByRole('option', { name: 'Директор (вище за ваші права)' }),
        ).toBeDisabled();
        expect(
            screen.getByRole('option', { name: 'Керівник зміни (вище за ваші права)' }),
        ).toBeDisabled();
        expect(screen.getByRole('option', { name: 'Паяльник' })).toBeEnabled();
    });

    it('leaves them pickable for a director, who may appoint his own rank', async () => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: ORG_CHART,
            viewerRank: 6,
        });
        renderCard();

        expect(await screen.findByRole('option', { name: 'Директор' })).toBeEnabled();
        expect(screen.getByRole('option', { name: 'Керівник зміни' })).toBeEnabled();
    });
});

/**
 * «БХ-1»: the card's «Посада» is grouped under the server's headings, and the
 * posts of «Інше» are the office key's -- greyed with the reason for HR, who
 * opens this card all day, and pickable for the group leader who holds it.
 */
describe('WorkerCardModal post field grouped, with the office key', () => {
    const HEADINGS = [
        { key: 'solderer', label: 'Паяльники' },
        { key: 'management', label: 'Керівництво' },
        { key: 'office', label: 'Інше' },
        { key: 'none', label: 'Без групи' },
    ];
    const POSTS = [
        {
            value: 'accountant',
            label: 'Бухгалтер',
            default_role_rank: 4,
            heading: 'office',
            office: true,
        },
        { value: 'solderer', label: 'Паяльник', default_role_rank: 0, heading: 'solderer' },
        { value: 'packer', label: 'Пакувальник', default_role_rank: 0, heading: 'none' },
    ];
    const NOTE = 'призначає керівник зміни або груп-лідер';

    it('files the posts under their headings and greys «Інше» for HR', async () => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: POSTS,
            viewerRank: 4,
            headings: HEADINGS,
            assignsOffice: false,
            officeNote: NOTE,
        });
        renderCard();

        const office = await screen.findByRole('group', { name: 'Інше' });
        expect(within(office).getByRole('option', { name: `Бухгалтер (${NOTE})` })).toBeDisabled();
        expect(
            within(screen.getByRole('group', { name: 'Паяльники' })).getByRole('option', {
                name: 'Паяльник',
            }),
        ).toBeEnabled();
        // The groups follow the headings, not the drag-order; «Без групи» last.
        expect(screen.getAllByRole('group').map((g) => g.getAttribute('label'))).toEqual([
            'Паяльники',
            'Інше',
            'Без групи',
        ]);
    });

    it('lets the holder of the key move a person onto «Бухгалтер»', async () => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: POSTS,
            viewerRank: 4,
            headings: HEADINGS,
            assignsOffice: true,
            officeNote: NOTE,
        });
        renderCard();
        await contactsLoaded();

        const option = await screen.findByRole('option', { name: 'Бухгалтер' });
        expect(option).toBeEnabled();
        await userEvent.selectOptions(screen.getByLabelText('Посада'), 'accountant');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));
        await userEvent.click(
            await screen.findByRole('button', { name: 'Застосувати права посади' }),
        );

        await waitFor(() =>
            expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(
                7,
                expect.objectContaining({ specialization: 'accountant' }),
            ),
        );
    });
});

/**
 * The two columns the office keeps, and the name it sometimes has to correct.
 *
 * Whether they appear at all is decided by the payload, not by the card: the
 * leaderboard ships «оформлення» and «Працює з» only to a holder of
 * `export_salary`, so on a foreman's copy of the roster the keys are simply not
 * there. `employed_since !== undefined` is that test — absent, not null, since
 * null is a real answer meaning «не вказано».
 */
describe('WorkerCardModal and the office columns', () => {
    const officeWorker = {
        ...worker,
        employment_kind: null,
        employed_since: null,
    } as StaffMember;

    it('draws nothing a foreman was never sent', async () => {
        renderCard();
        await contactsLoaded();

        expect(screen.queryByLabelText('Оформлення')).not.toBeInTheDocument();
        expect(screen.queryByLabelText('Працює з')).not.toBeInTheDocument();
    });

    it('sends both once the office fills them in', async () => {
        renderCard(officeWorker);
        await contactsLoaded();

        await userEvent.selectOptions(screen.getByLabelText('Оформлення'), 'official');
        await userEvent.type(screen.getByLabelText('Працює з'), '2019-04-01');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            employment_kind: 'official',
            employed_since: '2019-04-01',
        });
    });

    it('leaves an office column it was not asked about out of the payload', async () => {
        renderCard({ ...officeWorker, employment_kind: 'official' });
        await contactsLoaded();

        await userEvent.clear(screen.getByLabelText('Табельний номер'));
        await userEvent.type(screen.getByLabelText('Табельний номер'), '042');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1] ?? {};
        expect(payload).not.toHaveProperty('employment_kind');
        expect(payload).not.toHaveProperty('employed_since');
    });

    /**
     * The owner, 11.09.2026: a trainee post should put «Стажер» in the field.
     * A suggestion only — the columns stay independent (docs/database.md).
     */
    const withTraineePost = () =>
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [
                { value: 'solderer', label: 'Паяльник' },
                { value: 'trainee_solderer', label: 'Стажер паяльщик', is_trainee: true },
            ],
        });

    it('suggests «Стажер» for an empty filing when a trainee post is picked', async () => {
        withTraineePost();
        renderCard(officeWorker);
        await contactsLoaded();

        await screen.findByRole('option', { name: 'Стажер паяльщик' });
        await userEvent.selectOptions(screen.getByLabelText('Посада'), 'trainee_solderer');

        expect(screen.getByLabelText('Оформлення')).toHaveValue('trainee');
        expect(
            screen.getByText(
                'Посада стажерська — оформлення підставлено як «Стажер». Змініть, якщо на папері інакше.',
            ),
        ).toBeInTheDocument();
    });

    it('leaves a filled filing alone and says the mismatch is allowed', async () => {
        withTraineePost();
        renderCard({ ...officeWorker, employment_kind: 'unofficial' });
        await contactsLoaded();

        await screen.findByRole('option', { name: 'Стажер паяльщик' });
        await userEvent.selectOptions(screen.getByLabelText('Посада'), 'trainee_solderer');

        expect(screen.getByLabelText('Оформлення')).toHaveValue('unofficial');
        expect(
            screen.getByText('Посада стажерська, а оформлення — «Неофіційно». Це дозволено.'),
        ).toBeInTheDocument();
    });

    it('corrects a name, collapsing the spaces somebody typed', async () => {
        renderCard();
        await contactsLoaded();

        await userEvent.clear(screen.getByLabelText('Прізвище та ім’я'));
        await userEvent.type(screen.getByLabelText('Прізвище та ім’я'), 'Петренко  Іван');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            full_name: 'Петренко Іван',
        });
    });
});

/**
 * Opened from «До заповнення», the card says which blanks sent you here.
 *
 * Without it the tab hands over a card with nine fields and the reader has to
 * remember which of them the row said were empty — which is the click the tab
 * was built to save.
 */
describe('WorkerCardModal marks the blanks it was opened for', () => {
    it('rings the fields the worklist named, and no others', async () => {
        renderCard({ ...worker, employment_kind: null, employed_since: null }, [
            'phone',
            'employment_kind',
        ]);
        await contactsLoaded();

        expect(screen.getByLabelText('Телефон')).toHaveClass('border-warning');
        expect(screen.getByLabelText('Оформлення')).toHaveClass('border-warning');
        expect(screen.getByLabelText('Табельний номер')).not.toHaveClass('border-warning');
    });

    it('says nothing at all when the card was opened the ordinary way', async () => {
        renderCard();
        await contactsLoaded();

        expect(screen.getByLabelText('Телефон')).not.toHaveClass('border-warning');
    });
});

/**
 * Batch «Г5»: «ця людина звільнилась» lands on the HR manager's desk first,
 * so she archives from her own card — the same route, the same dialog and the
 * same words as the dossier's «Архівувати» («Ш-3»: the only way off the roster).
 */
describe('WorkerCardModal archives for a holder of archive_workers', () => {
    it('offers no «Архівувати» unless the caller says the viewer holds the right', async () => {
        renderCard();
        await contactsLoaded();

        expect(screen.queryByRole('button', { name: /Архівувати/ })).not.toBeInTheDocument();
    });

    it('archives with the number kept, and says so before it happens', async () => {
        vi.mocked(foremanApi.archiveWorker).mockResolvedValue({
            status: 'success',
            data: { mode: 'archive', full_name: 'Тестовий Працівник', unique_code: '007' },
        });
        renderCard(worker, undefined, true);
        await contactsLoaded();

        await userEvent.click(screen.getByRole('button', { name: /Архівувати/ }));

        expect(
            await screen.findByText(/лишається закріпленим за карткою назавжди/),
        ).toBeInTheDocument();
        const dialog = screen.getByRole('dialog', { name: /Архівувати Тестовий Працівник/ });
        await userEvent.click(within(dialog).getByRole('button', { name: 'Архівувати' }));

        await waitFor(() => expect(foremanApi.archiveWorker).toHaveBeenCalledWith(7, 'dismissed'));
        await waitFor(() => expect(onClose).toHaveBeenCalled());
    });

    it('sends nothing when the dialog is dismissed', async () => {
        renderCard(worker, undefined, true);
        await contactsLoaded();

        await userEvent.click(screen.getByRole('button', { name: /Архівувати/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(foremanApi.archiveWorker).not.toHaveBeenCalled();
        expect(onClose).not.toHaveBeenCalled();
    });

    it('keeps the card open and says why when the server refuses', async () => {
        // The ladder still stands: HR archives workers, not foremen. The
        // refusal arrives as the server's own words, not as a silent close.
        vi.mocked(foremanApi.archiveWorker).mockRejectedValue(
            new Error(
                'Відмова: архівувати керівництво можуть лише керівник зміни, директор і програміст!',
            ),
        );
        renderCard(worker, undefined, true);
        await contactsLoaded();

        await userEvent.click(screen.getByRole('button', { name: /Архівувати/ }));
        const dialog = await screen.findByRole('dialog', { name: /Архівувати Тестовий Працівник/ });
        await userEvent.click(within(dialog).getByRole('button', { name: 'Архівувати' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(/архівувати керівництво/);
        expect(onClose).not.toHaveBeenCalled();
    });
});

describe('WorkerCardModal and the «Прохід» line («ХК-3»)', () => {
    it('draws the door from the roster row', async () => {
        renderCard({
            ...worker,
            door: { status: 'pending', since: null, face: null, error: null },
        });
        await contactsLoaded();

        expect(screen.getByText('Прохід: очікує синхронізації')).toBeInTheDocument();
    });

    it('draws no line for a person the portal mirror does not hold', async () => {
        renderCard({ ...worker, door: null });
        await contactsLoaded();

        expect(screen.queryByText(/^Прохід:/)).not.toBeInTheDocument();
    });
});
