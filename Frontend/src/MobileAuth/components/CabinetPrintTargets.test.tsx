import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { CabinetPrintTargets } from './CabinetPrintTargets';
import { adminApi } from '@/api/admin.api';
import { staffApi } from '@/api/staff.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

/**
 * «Посада» on the cabinet's person list — the senior's half of «Р-15».
 *
 * The control exists because a senior welder could not make his own welder a
 * welder: the route asked for REGISTER_WORKERS, which opens the whole plant,
 * so the act was the foreman's. It is drawn from the session's
 * `assignable_posts` and from nothing else, which is what keeps the list it
 * offers and the list the save accepts one list — a dropdown holding a post
 * the server refuses is a control that can only produce a sentence.
 *
 * What is held here: it is not drawn for somebody with no posts to give; it
 * says what the person's post is now when that post is not one of his to
 * assign; it saves exactly the post field; and a refusal stays on screen under
 * the control rather than passing by as a toast.
 */

vi.mock('@/api/admin.api', () => ({
    adminApi: { updateWorkerProfile: vi.fn() },
}));

vi.mock('@/api/staff.api', () => ({
    staffApi: { printBadge: vi.fn() },
}));

const roster = vi.hoisted(() => ({
    workers: [
        {
            id: 7,
            unique_code: '031',
            full_name: 'Шевчук Андрій',
            system_role: 'worker',
            specialization: 'trainee',
            is_hidden: false,
            spec_order: 3,
            photo_version: null,
            print_role: null,
        },
        {
            id: 9,
            unique_code: '044',
            full_name: 'Мороз Петро',
            system_role: 'worker',
            specialization: 'welder',
            is_hidden: false,
            spec_order: 4,
            photo_version: null,
            print_role: 'welder',
        },
    ],
    refetch: vi.fn(),
}));

vi.mock('@/features/foreman/api/foremanQueries', () => ({
    useWorkersQuery: () => ({ data: roster.workers, error: null, refetch: roster.refetch }),
}));

const POSTS = [{ code: 'welder', label_uk: 'Зварник' }];

function renderTargets(over: { assignablePosts?: { code: string; label_uk: string }[] } = {}) {
    const onPrint = vi.fn();
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const view = render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <CabinetPrintTargets
                        foremanCode="042"
                        assignablePosts={over.assignablePosts ?? POSTS}
                        isPrinting={false}
                        onPrint={onPrint}
                    />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
    return { ...view, onPrint };
}

describe('CabinetPrintTargets — «Посада»', () => {
    beforeEach(() => {
        vi.mocked(adminApi.updateWorkerProfile).mockReset();
    });

    it('is not drawn for somebody with no posts to give', () => {
        renderTargets({ assignablePosts: [] });

        expect(screen.queryByLabelText('Посада')).not.toBeInTheDocument();
        // And the standing sentence under «Роль» still sends him to the foreman.
        expect(screen.getByText(/Посаду змінює бригадир або відділ кадрів/)).toBeInTheDocument();
    });

    it('says whose post it changes, and stops telling a senior to ask the foreman', async () => {
        const user = userEvent.setup();
        renderTargets();

        expect(screen.getByLabelText('Посада')).toBeDisabled();

        await user.click(screen.getByRole('button', { name: /Шевчук Андрій/ }));

        expect(screen.getByLabelText('Посада')).toBeEnabled();
        expect(
            screen.getByText(/Посаду цієї людини ви змінюєте в полі «Посада»/),
        ).toBeInTheDocument();
    });

    it('names the post the person wears when it is not one of his to assign', async () => {
        const user = userEvent.setup();
        renderTargets();

        // A trainee is on his roster and the post is not his to hand out, so
        // nothing is preselected — and the field says what the person is now
        // instead of standing empty.
        await user.click(screen.getByRole('button', { name: /Шевчук Андрій/ }));

        expect(screen.getByRole('option', { name: 'Зараз - «Стажер»' })).toBeInTheDocument();
        expect(screen.getByLabelText('Посада')).toHaveValue('');
    });

    it('shows the post already selected when it IS one of his', async () => {
        const user = userEvent.setup();
        renderTargets();

        await user.click(screen.getByRole('button', { name: /Мороз Петро/ }));

        expect(screen.getByLabelText('Посада')).toHaveValue('welder');
    });

    it('saves the post field and nothing else, and says what it became', async () => {
        const user = userEvent.setup();
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderTargets();

        await user.click(screen.getByRole('button', { name: /Шевчук Андрій/ }));
        await user.selectOptions(screen.getByLabelText('Посада'), 'welder');

        await waitFor(() =>
            expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(7, {
                specialization: 'welder',
            }),
        );
        expect(await screen.findByText('Шевчук Андрій - тепер «Зварник».')).toBeInTheDocument();
    });

    it('holds the server refusal under the control instead of letting it pass by', async () => {
        const user = userEvent.setup();
        vi.mocked(adminApi.updateWorkerProfile).mockRejectedValue(
            new Error('Ви змінюєте лише посаду. Решту картки редагує бригадир або відділ кадрів.'),
        );
        renderTargets();

        await user.click(screen.getByRole('button', { name: /Шевчук Андрій/ }));
        await user.selectOptions(screen.getByLabelText('Посада'), 'welder');

        expect(
            await screen.findByText(
                'Ви змінюєте лише посаду. Решту картки редагує бригадир або відділ кадрів.',
            ),
        ).toBeInTheDocument();
    });

    it('does not save when the chosen post is the one already worn', async () => {
        const user = userEvent.setup();
        renderTargets();

        await user.click(screen.getByRole('button', { name: /Мороз Петро/ }));
        await user.selectOptions(screen.getByLabelText('Посада'), 'welder');

        expect(adminApi.updateWorkerProfile).not.toHaveBeenCalled();
    });
});

/**
 * «Надрукувати бейдж» — the phone's half of «Т-1». The route existed and no
 * screen called it, so a foreman with a crew and no dossier open had no way to
 * hand a new man his badge. Held here: nothing prints before the person is
 * picked and the confirm is answered, the confirm says that the badge in hand
 * stops working, the outcome names the printer, and a refusal stays.
 */
describe('CabinetPrintTargets — «Надрукувати бейдж»', () => {
    beforeEach(() => {
        vi.mocked(staffApi.printBadge).mockReset();
    });

    it('waits for a person', () => {
        renderTargets();
        expect(screen.getByRole('button', { name: 'Надрукувати бейдж' })).toBeDisabled();
    });

    it('prints only after a confirm that says the old badge dies, and names the printer', async () => {
        vi.mocked(staffApi.printBadge).mockResolvedValue({
            issued: true,
            issued_at: '2026-10-03T07:10:00+03:00',
            issued_by_name: 'Бригадир Тест',
            printer: 'Принтер людей',
        });
        const user = userEvent.setup();
        renderTargets();

        await user.click(screen.getByRole('button', { name: /Мороз Петро/ }));
        await user.click(screen.getByRole('button', { name: 'Надрукувати бейдж: Мороз Петро' }));

        const dialog = await screen.findByRole('dialog', {
            name: 'Надрукувати бейдж для Мороз Петро?',
        });
        expect(dialog).toHaveTextContent('перестане діяти, щойно новий надрукується');
        expect(staffApi.printBadge).not.toHaveBeenCalled();

        await user.click(within(dialog).getByRole('button', { name: 'Надрукувати бейдж' }));

        await waitFor(() => expect(staffApi.printBadge).toHaveBeenCalledWith(9));
        expect(
            await screen.findByText(
                'Бейдж для Мороз Петро надруковано на «Принтер людей». Попередній більше не діє.',
            ),
        ).toBeInTheDocument();
    });

    it('prints nothing when the confirm is declined', async () => {
        const user = userEvent.setup();
        renderTargets();

        await user.click(screen.getByRole('button', { name: /Мороз Петро/ }));
        await user.click(screen.getByRole('button', { name: 'Надрукувати бейдж: Мороз Петро' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Скасувати' }));

        expect(staffApi.printBadge).not.toHaveBeenCalled();
    });

    it('keeps the refusal under the button, and drops it on the next pick', async () => {
        vi.mocked(staffApi.printBadge).mockRejectedValue(
            new Error('Принтер «Принтер людей» не відповідає - перевірте кабель і живлення.'),
        );
        const user = userEvent.setup();
        renderTargets();

        await user.click(screen.getByRole('button', { name: /Мороз Петро/ }));
        await user.click(screen.getByRole('button', { name: 'Надрукувати бейдж: Мороз Петро' }));
        await user.click(
            within(await screen.findByRole('dialog')).getByRole('button', {
                name: 'Надрукувати бейдж',
            }),
        );

        const refusal = await screen.findByText(
            'Принтер «Принтер людей» не відповідає - перевірте кабель і живлення.',
        );
        expect(refusal).toHaveClass('text-danger');

        await user.click(screen.getByRole('button', { name: /Шевчук Андрій/ }));
        expect(
            screen.queryByText(
                'Принтер «Принтер людей» не відповідає - перевірте кабель і живлення.',
            ),
        ).not.toBeInTheDocument();
    });
});
