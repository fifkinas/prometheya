import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import FailedTraineesPanel from './FailedTraineesPanel';
import { adminApi, type ArchivedWorker } from '@/api/admin.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getFailedTrainees: vi.fn(),
        getArchivedCard: vi.fn(),
        restoreWorker: vi.fn(),
    },
}));

vi.mock('@/api/foreman.api', () => ({
    foremanApi: {
        deleteWorker: vi.fn(),
        // `useSpecLabels` reads the session before it asks the dictionary.
        checkSession: vi.fn(),
    },
}));
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return { ...actual, staffApi: { getSpecializations: vi.fn() } };
});

/**
 * The moment the trial was ended, as the server stamps it.
 *
 * Held as a constant because the list row and the whole card have to agree on
 * it: the list's type allows a null stamp (a row written before the column
 * existed), the card's does not, and a card built by spreading a list row is
 * exactly where those two types meet.
 */
const STAMP = '2026-09-12T14:05:00+03:00';

const person = (over: Partial<ArchivedWorker> = {}): ArchivedWorker => ({
    id: 21,
    unique_code: '301',
    full_name: 'Стажер Степан',
    specialization: 'trainee',
    system_role: 'worker',
    archived_at: STAMP,
    archived_by: 'Бригадир Перший',
    archive_reason: 'internship_failed',
    ...over,
});

const STEPAN = person();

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
    return render(<FailedTraineesPanel canDelete={canDelete} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(adminApi.getFailedTrainees).mockResolvedValue([STEPAN]);
    vi.mocked(adminApi.restoreWorker).mockResolvedValue({
        status: 'success',
        data: {
            full_name: 'Стажер Степан',
            unique_code: '301',
            restored_to: 'internship',
            post_label: 'Стажер',
            is_trial_post: true,
        },
    });
    vi.mocked(foremanApi.checkSession).mockResolvedValue({
        status: 'success',
        permissions: ['register_workers'],
    });
    vi.mocked(staffApi.getSpecializations).mockResolvedValue({ posts: [] });
});

/**
 * «Не пройшли стажування» — a category of its own, not a corner of the archive.
 *
 * The owner, 12.09.2026: «не должны в архив попадать», and asked for
 * «отдельная колонка, отдельный фильтр, в отдельном всём». Under the floor
 * these people are stored like a leaver, because that pair of columns is what
 * takes somebody off the attendance and the tablets; on screen they are none of
 * it, and the word «архів» is never written about them.
 */
describe('FailedTraineesPanel', () => {
    it('asks its own list, not the archive', async () => {
        renderPanel();

        await waitFor(() => expect(adminApi.getFailedTrainees).toHaveBeenCalled());
        expect(await screen.findByText('Стажер Степан')).toBeInTheDocument();
        expect(screen.getByText('Не пройшли стажування: 1')).toBeInTheDocument();
    });

    it('says what happened and when, without the word «архів»', async () => {
        const { container } = renderPanel();

        const row = await screen.findByRole('button', { name: /Стажер Степан/ });
        expect(within(row).getByText('Не пройшов стажування')).toBeInTheDocument();
        expect(within(row).getByText(/Стажування не пройдено 12\.09\.2026/)).toBeInTheDocument();
        expect(within(row).getByText(/Бригадир Перший/)).toBeInTheDocument();
        // The owner's rule, checked over the whole panel rather than one row.
        expect(container.textContent).not.toMatch(/архів/i);
    });

    it('names the number that stays spoken for', async () => {
        renderPanel();

        expect(await screen.findByText(/№ 301/)).toBeInTheDocument();
        expect(
            screen.getByText(/Табельний номер лишається закріпленим за людиною/),
        ).toBeInTheDocument();
    });

    it('says nobody is here rather than showing an empty box', async () => {
        vi.mocked(adminApi.getFailedTrainees).mockResolvedValue([]);
        renderPanel();

        expect(await screen.findByText('Тут нікого немає')).toBeInTheDocument();
    });

    it('tells an empty search apart from an empty list', async () => {
        renderPanel();
        await screen.findByText('Стажер Степан');

        await userEvent.type(
            screen.getByLabelText('Пошук серед тих, хто не пройшов стажування'),
            'шевченко',
        );

        expect(screen.getByText('Нікого не знайдено')).toBeInTheDocument();
        expect(screen.queryByText('Тут нікого немає')).not.toBeInTheDocument();
    });

    it('finds somebody by the number on the refusal that sent HR here', async () => {
        vi.mocked(adminApi.getFailedTrainees).mockResolvedValue([
            STEPAN,
            person({ id: 22, unique_code: '302', full_name: 'Інший Іван' }),
        ]);
        renderPanel();
        await screen.findByText('Стажер Степан');

        await userEvent.type(
            screen.getByLabelText('Пошук серед тих, хто не пройшов стажування'),
            '302',
        );

        expect(screen.getByText('Інший Іван')).toBeInTheDocument();
        expect(screen.getByText('Знайдено 1 з 2')).toBeInTheDocument();
    });

    it('opens the whole card from the row', async () => {
        vi.mocked(adminApi.getArchivedCard).mockResolvedValue({
            ...STEPAN,
            // Said again rather than spread: a card is only ever fetched for
            // somebody who is off the roster, so the server always has this
            // stamp, and the card's schema says so by refusing null.
            archived_at: STAMP,
            phone: '+380671112233',
            email: 'stepan@example.com',
            photo_version: 1,
            employment_kind: 'official',
            employed_since: '2026-09-01',
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Стажер Степан/ }));

        expect(await screen.findByRole('dialog')).toBeInTheDocument();
        expect(adminApi.getArchivedCard).toHaveBeenCalledWith(21);
    });
});

/**
 * The way back is what earns this panel its own file.
 *
 * «Повернути» in the archive puts somebody back on the staff; here it puts them
 * back ON THE TRIAL — and the five qualifying days start from the end of the
 * previous trial, not from scratch. The sentence has to say that, because a
 * foreman who reads «заново» will expect the question tomorrow.
 */
describe('putting a failed trainee back on the trial', () => {
    it('says what comes back and when the question returns', async () => {
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: /Повернути на стажування/ }),
        );
        const dialog = await screen.findByRole('dialog');

        expect(dialog).toHaveTextContent(/знову з’явиться у явці, у ростері й на планшетах/);
        expect(dialog).toHaveTextContent(
            /після попереднього стажування набереться п’ять робочих днів/,
        );
        expect(dialog).not.toHaveTextContent(/заново/);
        expect(adminApi.restoreWorker).not.toHaveBeenCalled();
    });

    it('sends the restore once the question is agreed to', async () => {
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: /Повернути на стажування/ }),
        );
        // Scoped to the dialog: the row's button and the dialog's confirm both
        // say «Повернути на стажування», which is right on screen and ambiguous
        // to a query that searches the whole document.
        await userEvent.click(
            within(await screen.findByRole('dialog')).getByRole('button', {
                name: 'Повернути на стажування',
            }),
        );

        await waitFor(() => expect(adminApi.restoreWorker).toHaveBeenCalledWith(21));
        expect(await screen.findByText(/знову на стажуванні під номером 301/)).toBeInTheDocument();
    });

    /**
     * The one case where «повернути на стажування» is not what happens: the
     * director turned that post into an ordinary one while the person was off
     * the floor. Promising a question that will never come is worse than
     * saying so.
     */
    it('does not promise a trial the post can no longer give', async () => {
        vi.mocked(adminApi.restoreWorker).mockResolvedValue({
            status: 'success',
            data: {
                full_name: 'Стажер Степан',
                unique_code: '301',
                restored_to: 'staff',
                post_label: 'Паяльник',
                is_trial_post: false,
            },
        });
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: /Повернути на стажування/ }),
        );
        // Scoped to the dialog: the row's button and the dialog's confirm both
        // say «Повернути на стажування», which is right on screen and ambiguous
        // to a query that searches the whole document.
        await userEvent.click(
            within(await screen.findByRole('dialog')).getByRole('button', {
                name: 'Повернути на стажування',
            }),
        );

        expect(await screen.findByText(/вона вже не стажерська/)).toBeInTheDocument();
        expect(screen.queryByText(/знову на стажуванні/)).not.toBeInTheDocument();
    });

    it('says why the server refused instead of reporting a return that never happened', async () => {
        // Invariant 29: the server's own sentence, and never a success toast
        // over a failed write.
        vi.mocked(adminApi.restoreWorker).mockRejectedValue(
            new Error('Табельний номер 301 уже видано іншій людині.'),
        );
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: /Повернути на стажування/ }),
        );
        // Scoped to the dialog: the row's button and the dialog's confirm both
        // say «Повернути на стажування», which is right on screen and ambiguous
        // to a query that searches the whole document.
        await userEvent.click(
            within(await screen.findByRole('dialog')).getByRole('button', {
                name: 'Повернути на стажування',
            }),
        );

        expect(
            await screen.findByText('Табельний номер 301 уже видано іншій людині.'),
        ).toBeInTheDocument();
        expect(screen.queryByText(/знову на стажуванні/)).not.toBeInTheDocument();
    });
});

/**
 * The same irreversible action as in the archive, and deliberately the same
 * words: `removeForeverDialog` is one file both panels call, because the
 * sentence that would drift between two copies is the one about money.
 */
describe('erasing a failed trainee for good', () => {
    const dialogButton = async () =>
        within(await screen.findByRole('dialog')).getByRole('button', {
            name: 'Видалити назавжди',
        });

    beforeEach(() => {
        vi.mocked(foremanApi.deleteWorker).mockResolvedValue({
            status: 'success',
            data: { mode: 'delete', full_name: 'Стажер Степан', unique_code: '301' },
        });
    });

    it('draws no delete at all for a viewer without the right', async () => {
        renderPanel();
        await screen.findByText('Стажер Степан');

        expect(screen.queryByRole('button', { name: /Видалити назавжди/ })).not.toBeInTheDocument();
    });

    it('says what goes, what stays, and that nothing brings the person back', async () => {
        renderPanel({ canDelete: true });

        await userEvent.click(await screen.findByRole('button', { name: /Видалити назавжди/ }));
        const dialog = await screen.findByRole('dialog');

        expect(within(dialog).getByText(/табельний номер 301/)).toBeInTheDocument();
        expect(within(dialog).getByText(/зникне з екранів оплати/)).toBeInTheDocument();
        expect(within(dialog).getByText(/неоплачені дні, сервер відмовить/)).toBeInTheDocument();
        // The shared sentence says «цю людину», not «з архіву» — one of the two
        // panels that call it is not an archive.
        expect(
            within(dialog).getByText(/Повернути цю людину після цього неможливо/),
        ).toBeInTheDocument();
    });

    it('will not fire until the surname has been typed back', async () => {
        renderPanel({ canDelete: true });

        await userEvent.click(await screen.findByRole('button', { name: /Видалити назавжди/ }));
        const go = await dialogButton();
        expect(go).toBeDisabled();

        await userEvent.type(screen.getByLabelText(/Щоб підтвердити, введіть «Стажер»/), 'Стажер');
        await userEvent.click(go);

        await waitFor(() => expect(foremanApi.deleteWorker).toHaveBeenCalledWith(21, 'delete'));
        expect(await screen.findByText(/Номер 301 звільнено/)).toBeInTheDocument();
    });
});
