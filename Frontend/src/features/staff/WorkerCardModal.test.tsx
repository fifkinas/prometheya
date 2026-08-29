import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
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
        updateWorkerProfile: vi.fn(),
        updateWorkerRole: vi.fn(),
        uploadWorkerPhoto: vi.fn(),
        deleteWorkerPhoto: vi.fn(),
    },
}));
vi.mock('@/api/foreman.api', () => ({
    foremanApi: { deleteWorker: vi.fn() },
}));
vi.mock('@/api/staff.api', () => ({
    staffApi: { getSpecializations: vi.fn() },
}));

const worker = {
    id: 7,
    full_name: 'Тестовий Працівник',
    unique_code: '007',
    specialization: 'solderer',
    system_role: 'worker',
    is_elite: false,
    is_hidden: false,
    is_hidden_from_status: false,
} as StaffMember;

const onClose = vi.fn();

function renderCard(
    subject: StaffMember = worker,
    highlightFields?: string[],
    canArchive?: boolean,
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
    vi.mocked(staffApi.getSpecializations).mockResolvedValue([
        { value: 'solderer', label: 'Паяльник' },
        { value: 'welder', label: 'Зварювальник' },
    ]);
    vi.mocked(adminApi.getWorkerContacts).mockResolvedValue({
        phone: '+380501112233',
        email: 'old@example.com',
    });
    vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
    vi.mocked(adminApi.updateWorkerRole).mockResolvedValue({
        status: 'success',
        system_role: 'sub_admin',
        session_refreshed: true,
        needs_password: true,
    });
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
        renderCard({ ...worker, starts_on: '2026-09-01' });
        await contactsLoaded();

        await userEvent.clear(screen.getByLabelText('Дата виходу'));
        await userEvent.type(screen.getByLabelText('Дата виходу'), '2026-09-15');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            starts_on: '2026-09-15',
        });
    });

    it('offers the stored start date back for cancelling', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockClear();
        renderCard({ ...worker, starts_on: '2026-09-01' });
        await contactsLoaded();

        expect(screen.getByLabelText('Дата виходу')).toHaveValue('2026-09-01');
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
 * A post change is not a rights change — but it must stop being a silent
 * non-change either.
 *
 * «Довідник посад» has always held a default role per post, and until
 * 26.08.2026 only registration read it. Move somebody onto «Бригадир»
 * afterwards and the dictionary said foreman while the account stayed
 * «Працівник» (audit M-3). The server now answers the save with the question;
 * the card asks it out loud and grants nothing unless the answer is yes.
 */
describe('WorkerCardModal post change and the rights that come with it', () => {
    const suggestion = {
        spec_code: 'welder',
        spec_label: 'Зварювальник',
        role_code: 'sub_admin',
        role_label: 'Бригадир',
        current_role_code: 'worker',
        current_role_label: 'Працівник',
    };

    /** Change the post and save — the only way the server offers a suggestion. */
    async function changePost() {
        renderCard();
        await contactsLoaded();
        await userEvent.selectOptions(screen.getByLabelText('Посада'), 'welder');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));
    }

    it('applies the post default once the question is answered yes', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({
            status: 'success',
            data: { role_suggestion: suggestion },
        });

        await changePost();

        expect(
            await screen.findByText(/Посада «Зварювальник» за замовчуванням дає «Бригадир»/),
        ).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Так, застосувати' }));

        await waitFor(() => expect(adminApi.updateWorkerRole).toHaveBeenCalledWith(7, 'sub_admin'));
    });

    it('leaves the rights where they are when the answer is no', async () => {
        // The post is saved either way: the card said «Картку збережено» before
        // the question was asked, and «Залишити права як є» must not undo it.
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({
            status: 'success',
            data: { role_suggestion: suggestion },
        });

        await changePost();
        await userEvent.click(await screen.findByRole('button', { name: 'Залишити права як є' }));

        await waitFor(() => expect(onClose).toHaveBeenCalled());
        expect(adminApi.updateWorkerRole).not.toHaveBeenCalled();
        expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(
            7,
            expect.objectContaining({ specialization: 'welder' }),
        );
    });

    it('asks nothing when the post already matches the rights', async () => {
        // The server decides that, not the card: no suggestion, no dialog.
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({
            status: 'success',
            data: { role_suggestion: null },
        });

        await changePost();

        await waitFor(() => expect(onClose).toHaveBeenCalled());
        expect(screen.queryByText(/за замовчуванням дає/)).not.toBeInTheDocument();
        expect(adminApi.updateWorkerRole).not.toHaveBeenCalled();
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
 * and archive_workers split off delete_workers so she can act on it from her
 * own card — the same route and the same words as the dossier's «В архів»,
 * without the delete button that frees a payroll number.
 */
describe('WorkerCardModal archives for a holder of archive_workers', () => {
    it('offers no «В архів» unless the caller says the viewer holds the right', async () => {
        renderCard();
        await contactsLoaded();

        expect(screen.queryByRole('button', { name: /В архів/ })).not.toBeInTheDocument();
    });

    it('archives with the number kept, and says so before it happens', async () => {
        vi.mocked(foremanApi.deleteWorker).mockResolvedValue({
            status: 'success',
            data: { mode: 'archive', full_name: 'Тестовий Працівник', unique_code: '007' },
        });
        renderCard(worker, undefined, true);
        await contactsLoaded();

        await userEvent.click(screen.getByRole('button', { name: /В архів/ }));

        expect(
            await screen.findByText(/лишається закріпленим за ним назавжди/),
        ).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Перевести в архів' }));

        await waitFor(() => expect(foremanApi.deleteWorker).toHaveBeenCalledWith(7, 'archive'));
        await waitFor(() => expect(onClose).toHaveBeenCalled());
    });

    it('sends nothing when the confirmation is dismissed', async () => {
        renderCard(worker, undefined, true);
        await contactsLoaded();

        await userEvent.click(screen.getByRole('button', { name: /В архів/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(foremanApi.deleteWorker).not.toHaveBeenCalled();
        expect(onClose).not.toHaveBeenCalled();
    });

    it('keeps the card open and says why when the server refuses', async () => {
        // The ladder still stands: HR archives workers, not foremen. The
        // refusal arrives as the server's own words, not as a silent close.
        vi.mocked(foremanApi.deleteWorker).mockRejectedValue(
            new Error('Відмова: архівувати керівництво може лише «Керівник»!'),
        );
        renderCard(worker, undefined, true);
        await contactsLoaded();

        await userEvent.click(screen.getByRole('button', { name: /В архів/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Перевести в архів' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(/архівувати керівництво/);
        expect(onClose).not.toHaveBeenCalled();
    });
});
