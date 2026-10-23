import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
    accessesApi,
    type AccessRegistry,
    type OffboardingChecklist,
    type OffboardingStep,
    type SharedAccess,
} from '@/api/accesses.api';
import { ApiError } from '@/api/client';
import { ToastProvider } from '@/components/ui';
import AccessesCard from './AccessesCard';

vi.mock('@/api/accesses.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/accesses.api')>();
    return {
        ...actual,
        accessesApi: {
            getRegistry: vi.fn(),
            createAccess: vi.fn(),
            addHolder: vi.fn(),
            closeHolder: vi.fn(),
            markRotated: vi.fn(),
            getChecklists: vi.fn(),
            getWorkerChecklists: vi.fn(),
            completeStep: vi.fn(),
            skipStep: vi.fn(),
        },
    };
});

const person = (id: number, full_name: string, spec_order = 50) => ({
    id,
    full_name,
    spec_order,
    archived: false,
});

const MAIL: SharedAccess = {
    id: 1,
    name: 'Пошта складу',
    kind: 'mailbox',
    rotation: 'manual',
    owner: person(7, 'Комірник Олег'),
    vault_item_hint: 'Офіс / Пошта складу',
    last_rotated_at: null,
    notes: null,
    is_active: true,
    created_at: '2026-10-23T10:00:00+03:00',
    holders: [
        {
            holder_id: 31,
            granted_at: '2026-10-01T10:00:00+03:00',
            person: person(9, 'Тримач Іван'),
        },
    ],
};

const KEY: SharedAccess = {
    ...MAIL,
    id: 2,
    name: 'Ключ від складу',
    kind: 'key',
    rotation: 'retrieve',
    vault_item_hint: null,
    holders: [],
};

const REGISTRY: AccessRegistry = {
    accesses: [MAIL, KEY],
    // Deliberately out of order: the picker sorts by «посада → прізвище → id».
    people: [person(9, 'Тримач Іван', 60), person(7, 'Комірник Олег', 10), person(5, 'Аліна', 60)],
};

const step = (over: Partial<OffboardingStep>): OffboardingStep => ({
    id: 101,
    title: 'Змінити пароль: Пошта складу',
    kind: 'access',
    status: 'open',
    note: null,
    due_at: '2026-10-24T10:00:00+03:00',
    done_at: null,
    overdue: false,
    assignee: person(7, 'Комірник Олег'),
    done_by: null,
    can_act: true,
    ...over,
});

const CHECKLIST: OffboardingChecklist = {
    id: 41,
    person: person(9, 'Пішов Петро'),
    archived_at: '2026-10-23T10:00:00+03:00',
    status: 'open',
    closed_at: null,
    open_steps: 1,
    total_steps: 2,
    oldest_due: '2026-10-24T10:00:00+03:00',
    steps: [
        step({
            id: 100,
            title: 'Вхід на сайт закрито: завершено сесій — 2',
            kind: 'sessions',
            status: 'done',
            done_at: '2026-10-23T10:00:00+03:00',
            done_by: person(1, 'Директор'),
            can_act: false,
        }),
        step({ overdue: true }),
    ],
};

function renderCard() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <AccessesCard />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(accessesApi.getRegistry).mockResolvedValue(REGISTRY);
    vi.mocked(accessesApi.getChecklists).mockResolvedValue([CHECKLIST]);
});

describe('AccessesCard («И-5b»)', () => {
    it('with nothing in it, says what to do rather than drawing an empty table', async () => {
        vi.mocked(accessesApi.getRegistry).mockResolvedValue({ accesses: [], people: [] });
        vi.mocked(accessesApi.getChecklists).mockResolvedValue([]);
        renderCard();

        expect(
            await screen.findByText(/Реєстр порожній\. Додайте спільну пошту/),
        ).toBeInTheDocument();
        expect(screen.getByText(/Відкритих списків немає/)).toBeInTheDocument();
    });

    it('lists each access with its owner, vault item and holders; a key has no password to mark', async () => {
        renderCard();

        const mail = (await screen.findByText('Пошта складу')).closest('li') as HTMLElement;
        expect(within(mail).getByText('Комірник Олег')).toBeInTheDocument();
        expect(within(mail).getByText('Офіс / Пошта складу')).toBeInTheDocument();
        expect(within(mail).getByText('ще не відмічали')).toBeInTheDocument();
        expect(within(mail).getByText('Тримач Іван')).toBeInTheDocument();
        expect(
            within(mail).getByRole('button', { name: 'Відмічено: пароль змінено' }),
        ).toBeInTheDocument();

        const key = screen.getByText('Ключ від складу').closest('li') as HTMLElement;
        expect(within(key).getByText('нікого не записано')).toBeInTheDocument();
        expect(within(key).getByText('пароля немає — забирають')).toBeInTheDocument();
        expect(
            within(key).queryByRole('button', { name: 'Відмічено: пароль змінено' }),
        ).not.toBeInTheDocument();
    });

    it('«Додати доступ» closes on success and sends what was typed', async () => {
        vi.mocked(accessesApi.createAccess).mockResolvedValue(3);
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Додати доступ' }));
        const dialog = await screen.findByRole('dialog');
        const submit = within(dialog).getByRole('button', { name: 'Додати доступ' });
        expect(submit).toBeDisabled();
        expect(within(dialog).getByText('Назвіть доступ')).toBeInTheDocument();

        await user.type(within(dialog).getByLabelText('Назва'), 'Кабінет постачальника');
        const owner = within(dialog).getByLabelText('Відповідальний');
        // The picker is in the canonical order: the post's rank first, then the name.
        expect(
            within(owner)
                .getAllByRole('option')
                .map((o) => o.textContent),
        ).toEqual(['Оберіть людину', 'Комірник Олег', 'Аліна', 'Тримач Іван']);
        await user.selectOptions(owner, '7');
        await user.click(submit);

        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(accessesApi.createAccess).toHaveBeenCalledWith(
            expect.objectContaining({
                name: 'Кабінет постачальника',
                kind: 'mailbox',
                rotation: 'manual',
                owner_worker_id: 7,
            }),
        );
    });

    it('a refused «Додати доступ» keeps the dialog and says the server’s reason', async () => {
        vi.mocked(accessesApi.createAccess).mockRejectedValue(
            new ApiError(409, { detail: 'Доступ з такою назвою вже є' }),
        );
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Додати доступ' }));
        const dialog = await screen.findByRole('dialog');
        await user.type(within(dialog).getByLabelText('Назва'), 'Пошта складу');
        await user.selectOptions(within(dialog).getByLabelText('Відповідальний'), '7');
        await user.click(within(dialog).getByRole('button', { name: 'Додати доступ' }));

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'Доступ з такою назвою вже є',
        );
        expect(screen.getByRole('dialog')).toBeInTheDocument();
        expect(within(dialog).getByLabelText('Назва')).toHaveValue('Пошта складу');
    });

    it('«Закрити» on a holder asks once, names the person and closes that row', async () => {
        vi.mocked(accessesApi.closeHolder).mockResolvedValue(undefined);
        const user = userEvent.setup();
        renderCard();

        await user.click(
            await screen.findByRole('button', {
                name: 'Закрити тримача Тримач Іван для «Пошта складу»',
            }),
        );
        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('Тримач Іван більше не тримає «Пошта складу»');
        await user.click(within(dialog).getByRole('button', { name: 'Закрити тримача' }));

        await waitFor(() => expect(accessesApi.closeHolder).toHaveBeenCalledWith(31));
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    });

    it('«Додати тримача» offers only the people who do not hold it yet', async () => {
        vi.mocked(accessesApi.addHolder).mockResolvedValue(32);
        const user = userEvent.setup();
        renderCard();

        const mail = (await screen.findByText('Пошта складу')).closest('li') as HTMLElement;
        await user.click(within(mail).getByRole('button', { name: 'Додати тримача' }));
        const dialog = await screen.findByRole('dialog');
        const picker = within(dialog).getByLabelText('Хто тримає доступ');
        expect(within(picker).queryByText('Тримач Іван')).not.toBeInTheDocument();
        await user.selectOptions(picker, '5');
        await user.click(within(dialog).getByRole('button', { name: 'Записати тримача' }));

        await waitFor(() => expect(accessesApi.addHolder).toHaveBeenCalledWith(1, 5));
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    });

    it('the open checklist shows the done proof and the overdue step with its two buttons', async () => {
        renderCard();

        const list = await screen.findByRole('region', { name: 'Офбординг: Пішов Петро' });
        expect(
            within(list).getByText('Вхід на сайт закрито: завершено сесій — 2'),
        ).toBeInTheDocument();
        expect(within(list).getByText('прострочено')).toBeInTheDocument();
        expect(within(list).getAllByRole('button', { name: 'Виконано' })).toHaveLength(1);
    });

    it('«Виконано» closes the step on the server', async () => {
        vi.mocked(accessesApi.completeStep).mockResolvedValue({
            status: 'done',
            checklist_closed: true,
        });
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Виконано' }));

        await waitFor(() => expect(accessesApi.completeStep).toHaveBeenCalledWith(101));
        expect(
            await screen.findByText(/Список офбордингу «Пішов Петро» закрито/),
        ).toBeInTheDocument();
    });

    it('«Пропустити — чому?» will not send without a reason, and sends the reason typed', async () => {
        vi.mocked(accessesApi.skipStep).mockResolvedValue({
            status: 'skipped',
            checklist_closed: true,
        });
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Пропустити — чому?' }));
        const send = screen.getByRole('button', { name: 'Пропустити крок' });
        expect(send).toBeDisabled();
        expect(screen.getByText('Без причини крок не пропустити')).toBeInTheDocument();

        await user.type(
            screen.getByLabelText('Чому пропущено «Змінити пароль: Пошта складу»'),
            'Пароля він не знав',
        );
        await user.click(send);

        await waitFor(() =>
            expect(accessesApi.skipStep).toHaveBeenCalledWith(101, 'Пароля він не знав'),
        );
        await waitFor(() =>
            expect(
                screen.queryByRole('button', { name: 'Пропустити крок' }),
            ).not.toBeInTheDocument(),
        );
    });

    it('a refused step keeps the reason and says why', async () => {
        vi.mocked(accessesApi.skipStep).mockRejectedValue(
            new ApiError(409, { detail: 'Список скасовано — людина повернулася на роботу' }),
        );
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Пропустити — чому?' }));
        const field = screen.getByLabelText('Чому пропущено «Змінити пароль: Пошта складу»');
        await user.type(field, 'Причина');
        await user.click(screen.getByRole('button', { name: 'Пропустити крок' }));

        expect(
            await screen.findByText('Список скасовано — людина повернулася на роботу'),
        ).toBeInTheDocument();
        expect(field).toHaveValue('Причина');
    });
});
