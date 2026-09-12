import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import ArchivedWorkersPanel from './ArchivedWorkersPanel';
import { adminApi, type ArchivedWorker } from '@/api/admin.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getArchivedWorkers: vi.fn(),
        getArchivedCard: vi.fn(),
        restoreWorker: vi.fn(),
    },
}));

vi.mock('@/api/foreman.api', () => ({
    foremanApi: {
        deleteWorker: vi.fn(),
        // The card names the post through the dictionary since «Е5», and the
        // hook behind it reads the session to learn whether it may ask.
        checkSession: vi.fn(),
    },
}));
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return { ...actual, staffApi: { getSpecializations: vi.fn() } };
});

const person = (over: Partial<ArchivedWorker>): ArchivedWorker => ({
    id: 12,
    unique_code: '101',
    full_name: 'Пішов Петро',
    specialization: 'solderer',
    system_role: 'worker',
    archived_at: '2026-08-20T10:15:00+03:00',
    archived_by: 'Директор Дмитро',
    // Everybody archived before «К-N16» carries no reason, and that is the
    // ordinary row here: the plant knows they left and not why.
    archive_reason: null,
    ...over,
});

const leaver = person({});
const CROWD = [
    leaver,
    person({ id: 13, unique_code: '102', full_name: 'Вийшла Оксана' }),
    person({ id: 14, unique_code: '203', full_name: 'Звільнився Богдан' }),
];

function renderPanel({ canDelete = false }: { canDelete?: boolean } = {}) {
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
    return render(<ArchivedWorkersPanel canDelete={canDelete} />, { wrapper });
}

const search = () => screen.getByLabelText('Пошук в архіві');

/**
 * The list exists because of a refusal elsewhere: reusing a reserved number is
 * answered with «закріплений за: Пішов Петро — в архіві», and the person named
 * appears on no roster. Without this panel that message names a ghost.
 */
describe('ArchivedWorkersPanel', () => {
    beforeEach(() => {
        vi.mocked(adminApi.getArchivedWorkers).mockResolvedValue([leaver]);
        vi.mocked(adminApi.restoreWorker).mockResolvedValue({
            status: 'success',
            data: { full_name: 'Пішов Петро', unique_code: '101' },
        });
    });

    it('shows who is inside without being unfolded first', async () => {
        // It is a tab of «Люди» now, not a footnote under one: a panel opened
        // on purpose has no business hiding what it is for.
        renderPanel();

        expect(await screen.findByText('Пішов Петро')).toBeInTheDocument();
        expect(screen.getByText('В архіві: 1')).toBeInTheDocument();
    });

    it('names the person and the number still held by them', async () => {
        renderPanel();

        expect(await screen.findByText('Пішов Петро')).toBeInTheDocument();
        expect(screen.getByText(/№ 101/)).toBeInTheDocument();
        expect(screen.getByText(/Директор Дмитро/)).toBeInTheDocument();
    });

    it('puts somebody back under the number that stayed theirs', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Повернути/ }));
        expect(await screen.findByText(/під своїм табельним номером 101/)).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Повернути у штат' }));

        await waitFor(() => {
            expect(adminApi.restoreWorker).toHaveBeenCalledWith(12);
        });
    });

    it('says the archive is empty rather than showing an empty box', async () => {
        vi.mocked(adminApi.getArchivedWorkers).mockResolvedValue([]);
        renderPanel();

        expect(await screen.findByText('Архів порожній')).toBeInTheDocument();
    });
});

/**
 * The owner, 28.08.2026: an archived person cannot be tapped and none of their
 * details can be read. The row was a plain div, so the archive was the one
 * screen in the product where a name led nowhere.
 */
describe('opening an archived person', () => {
    const CARD = {
        ...leaver,
        archived_at: '2026-08-20T10:15:00+03:00',
        phone: '+380671112233',
        email: 'petro@example.com',
        photo_version: 3,
        employment_kind: 'official',
        employed_since: '2021-04-01',
    };

    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(adminApi.getArchivedWorkers).mockResolvedValue([leaver]);
        vi.mocked(adminApi.getArchivedCard).mockResolvedValue(CARD);
        vi.mocked(foremanApi.checkSession).mockResolvedValue({
            status: 'success',
            permissions: ['register_workers'],
        });
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({ posts: [] });
    });

    it('opens the whole card from the row', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Пішов Петро/ }));

        expect(await screen.findByRole('dialog')).toBeInTheDocument();
        expect(adminApi.getArchivedCard).toHaveBeenCalledWith(12);
        // The three things the list deliberately does not carry.
        expect(screen.getByText('+380671112233')).toBeInTheDocument();
        expect(screen.getByText('petro@example.com')).toBeInTheDocument();
        expect(screen.getByText('Офіційно')).toBeInTheDocument();
    });

    /**
     * Everybody the D1 migration re-pointed wears `post_N` now, five of them
     * archived. The card printed the bundle code under the post, so the one
     * screen where a leaver's details are read said «Паяльник» and then
     * «post_1» directly beneath it.
     */
    it('prints no bundle line for somebody wearing their post', async () => {
        vi.mocked(adminApi.getArchivedCard).mockResolvedValue({
            ...CARD,
            system_role: 'post_1',
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Пішов Петро/ }));
        const card = await screen.findByRole('dialog');

        expect(within(card).getByText('№ 101 · Паяльник')).toBeInTheDocument();
        expect(within(card).queryByText('post_1')).not.toBeInTheDocument();
    });

    /**
     * «Е5»: the code stored on a leaver is an English slug, and this card is
     * the only place their post is ever read again.
     */
    it('names a post the director typed rather than printing its slug', async () => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'motalnyk', label: 'Мотальник' }],
        });
        vi.mocked(adminApi.getArchivedCard).mockResolvedValue({
            ...CARD,
            specialization: 'motalnyk',
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Пішов Петро/ }));
        const card = await screen.findByRole('dialog');

        await waitFor(() =>
            expect(within(card).getByText('№ 101 · Мотальник')).toBeInTheDocument(),
        );
    });

    it('falls back to the shipped map for a post the dictionary no longer offers', async () => {
        // /admin/specializations lists the ASSIGNABLE posts, so a leaver whose
        // post has since been retired is not in it. The static map answers, and
        // the person beside them proves the dictionary really did land.
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'motalnyk', label: 'Мотальник' }],
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Пішов Петро/ }));
        const card = await screen.findByRole('dialog');

        await waitFor(() => expect(staffApi.getSpecializations).toHaveBeenCalled());
        expect(within(card).getByText('№ 101 · Паяльник')).toBeInTheDocument();
    });

    it('still prints the bundle when it is one a person was given by name', async () => {
        vi.mocked(adminApi.getArchivedCard).mockResolvedValue({
            ...CARD,
            system_role: 'sub_admin',
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Пішов Петро/ }));

        expect(within(await screen.findByRole('dialog')).getByText('Бригадир')).toBeInTheDocument();
    });

    it('offers nothing to edit, because every edit route refuses an archived row', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Пішов Петро/ }));
        const card = await screen.findByRole('dialog');

        expect(within(card).queryByRole('textbox')).not.toBeInTheDocument();
        expect(within(card).queryByRole('combobox')).not.toBeInTheDocument();
        expect(within(card).queryByRole('switch')).not.toBeInTheDocument();
    });

    it('says why the payroll number is still spoken for', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Пішов Петро/ }));

        expect(
            await screen.findByText(/Табельний номер 101 закріплений за цією людиною назавжди/),
        ).toBeInTheDocument();
    });

    it('leaves «Повернути» outside the row button, where it can still be pressed', async () => {
        // A button inside a button is invalid markup and the inner one stops
        // reaching the DOM; the two also do genuinely different things.
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Повернути/ }));

        expect(await screen.findByText(/під своїм табельним номером 101/)).toBeInTheDocument();
        expect(adminApi.getArchivedCard).not.toHaveBeenCalled();
    });
});

/**
 * The archive holds the payroll number, and holding it is the whole point —
 * so releasing one is the single action in this panel that no other screen
 * can take back. It is gated twice: on `delete_workers`, and on the surname.
 */
describe('erasing an archived person for good', () => {
    /** The row's button and the dialog's carry the same words; scope matters. */
    const dialogButton = async () =>
        within(await screen.findByRole('dialog')).getByRole('button', {
            name: 'Видалити назавжди',
        });

    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(adminApi.getArchivedWorkers).mockResolvedValue([leaver]);
        vi.mocked(foremanApi.deleteWorker).mockResolvedValue({
            status: 'success',
            data: { mode: 'delete', full_name: 'Пішов Петро', unique_code: '101' },
        });
    });

    it('draws no delete at all for a viewer without the right', async () => {
        // HR archives people (`archive_workers`) and that is a separate right
        // from erasing them — an HR viewer sees this list and no delete on it.
        renderPanel();
        await screen.findByText('Пішов Петро');

        expect(screen.queryByRole('button', { name: /Видалити назавжди/ })).not.toBeInTheDocument();
    });

    it('says what goes and what stays without the name on it', async () => {
        renderPanel({ canDelete: true });

        await userEvent.click(await screen.findByRole('button', { name: /Видалити назавжди/ }));
        const dialog = await screen.findByRole('dialog');

        expect(within(dialog).getByText(/табельний номер 101/)).toBeInTheDocument();
        expect(within(dialog).getByText(/«Видалений працівник»/)).toBeInTheDocument();
        expect(within(dialog).getByText(/неможливо/)).toBeInTheDocument();
    });

    it('does not promise that the money survives, because the debt does not', async () => {
        // The old wording promised «залишаться в журналах» of the past shifts'
        // pay — true of the payroll workbook's pooled row and false of
        // everything to do with what is still owed: after the delete the
        // person's days and payouts are gone from every payments screen. It
        // read as «нічого не втратиться» to the one operator who has to find
        // them again.
        renderPanel({ canDelete: true });

        await userEvent.click(await screen.findByRole('button', { name: /Видалити назавжди/ }));
        const dialog = await screen.findByRole('dialog');

        expect(within(dialog).getByText(/зникне з екранів оплати/)).toBeInTheDocument();
        expect(within(dialog).getByText(/неоплачені дні, сервер відмовить/)).toBeInTheDocument();
        expect(within(dialog).queryByText(/залишаться в журналах/)).not.toBeInTheDocument();
    });

    it('repeats the server refusal about the unpaid days word for word', async () => {
        // Invariant 29: the server now refuses the delete with 409 and names
        // the count and the repair. A generic «не вдалося видалити» would hide
        // the only sentence the operator can act on.
        vi.mocked(foremanApi.deleteWorker).mockRejectedValue(
            new Error('За цією людиною 3 неоплачені дні — спершу закрийте виплату.'),
        );
        renderPanel({ canDelete: true });

        await userEvent.click(await screen.findByRole('button', { name: /Видалити назавжди/ }));
        await userEvent.type(screen.getByLabelText(/Щоб підтвердити/), 'Пішов');
        await userEvent.click(await dialogButton());

        expect(
            await screen.findByText('За цією людиною 3 неоплачені дні — спершу закрийте виплату.'),
        ).toBeInTheDocument();
    });

    it('reports the deletion without guessing the person’s gender', async () => {
        // The masculine «видалений» was printed over every woman in the
        // archive. The neuter «видалено» agrees with «картку», not the name.
        renderPanel({ canDelete: true });

        await userEvent.click(await screen.findByRole('button', { name: /Видалити назавжди/ }));
        await userEvent.type(screen.getByLabelText(/Щоб підтвердити/), 'Пішов');
        await userEvent.click(await dialogButton());

        expect(await screen.findByText(/Картку Пішов Петро видалено назавжди/)).toBeInTheDocument();
        expect(screen.queryByText(/видалений назавжди/)).not.toBeInTheDocument();
    });

    it('will not fire until the surname has been typed back', async () => {
        renderPanel({ canDelete: true });

        await userEvent.click(await screen.findByRole('button', { name: /Видалити назавжди/ }));
        const go = await dialogButton();
        const box = screen.getByLabelText(/Щоб підтвердити, введіть «Пішов»/);

        expect(go).toBeDisabled();

        // A prefix is not the name: half a surname is half a reflex.
        await userEvent.type(box, 'Пішо');
        expect(go).toBeDisabled();

        await userEvent.type(box, 'в');
        expect(go).toBeEnabled();

        await userEvent.click(go);

        await waitFor(() => {
            expect(foremanApi.deleteWorker).toHaveBeenCalledWith(12, 'delete');
        });
        expect(await screen.findByText(/Номер 101 звільнено/)).toBeInTheDocument();
    });

    it('does not ask the surname of the person the last dialog was about', async () => {
        // The typed answer is cleared when a dialog opens, not when it closes:
        // otherwise cancelling and reopening arrives already satisfied.
        renderPanel({ canDelete: true });

        await userEvent.click(await screen.findByRole('button', { name: /Видалити назавжди/ }));
        await userEvent.type(screen.getByLabelText(/Щоб підтвердити/), 'Пішов');
        await userEvent.click(screen.getByRole('button', { name: 'Скасувати' }));

        await userEvent.click(await screen.findByRole('button', { name: /Видалити назавжди/ }));

        expect(await dialogButton()).toBeDisabled();
        expect(foremanApi.deleteWorker).not.toHaveBeenCalled();
    });
});

/**
 * «К-N16»: the archive says WHY somebody is in it, and the failed trainees are
 * this list narrowed to one reason rather than a screen of their own. The
 * badge and the chips read the same rule the server holds — `lib/workerStatus`
 * here, `core/worker_status.py` there.
 */
describe('the reason somebody is in the archive', () => {
    const FAILED = person({
        id: 21,
        unique_code: '301',
        full_name: 'Стажер Степан',
        archive_reason: 'internship_failed',
    });

    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(adminApi.getArchivedWorkers).mockResolvedValue([leaver, FAILED]);
    });

    it('badges every row with the reason, and says the plain word without one', async () => {
        renderPanel();

        const failed = await screen.findByRole('button', { name: /Стажер Степан/ });
        expect(within(failed).getByText('Не пройшов стажування')).toBeInTheDocument();

        // Archived before the column existed: the plant knows they left and
        // not why, so the row says «Звільнений» rather than inventing a state.
        const left = screen.getByRole('button', { name: /Пішов Петро/ });
        expect(within(left).getByText('Звільнений')).toBeInTheDocument();
    });

    it('narrows to the failed trainees without opening another screen', async () => {
        renderPanel();
        await screen.findByText('Стажер Степан');

        await userEvent.click(screen.getByRole('button', { name: 'Не пройшов стажування' }));

        expect(screen.getByText('Стажер Степан')).toBeInTheDocument();
        expect(screen.queryByText('Пішов Петро')).not.toBeInTheDocument();
    });

    it('blames the chosen reason, not the search box, for an empty result', async () => {
        // Two different next steps, so two different sentences.
        vi.mocked(adminApi.getArchivedWorkers).mockResolvedValue([leaver]);
        renderPanel();
        await screen.findByText('Пішов Петро');

        await userEvent.click(screen.getByRole('button', { name: 'Не пройшов стажування' }));

        expect(screen.getByText(/З такою причиною в архіві немає нікого/)).toBeInTheDocument();
    });
});

describe('searching the archive', () => {
    beforeEach(() => {
        vi.mocked(adminApi.getArchivedWorkers).mockResolvedValue(CROWD);
    });

    it('finds a leaver by part of their surname', async () => {
        renderPanel();
        await screen.findByText('Пішов Петро');

        await userEvent.type(search(), 'оксан');

        expect(screen.getByText('Вийшла Оксана')).toBeInTheDocument();
        expect(screen.queryByText('Пішов Петро')).not.toBeInTheDocument();
    });

    it('answers «за ким закріплений цей номер» from the number itself', async () => {
        // The refusal that sends people here quotes the number, not the name.
        renderPanel();
        await screen.findByText('Пішов Петро');

        await userEvent.type(search(), '203');

        expect(screen.getByText('Звільнився Богдан')).toBeInTheDocument();
        expect(screen.getByText('Знайдено 1 з 3')).toBeInTheDocument();
    });

    it('tells an empty result apart from an empty archive', async () => {
        renderPanel();
        await screen.findByText('Пішов Петро');

        await userEvent.type(search(), 'шевченко');

        expect(screen.getByText('Нікого не знайдено')).toBeInTheDocument();
        expect(screen.queryByText('Архів порожній')).not.toBeInTheDocument();
    });
});
