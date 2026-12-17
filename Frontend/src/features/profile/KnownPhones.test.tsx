/**
 * The known phones in the cabinet («СК-30»): the list, the forget that names what
 * ends, and the question that only a trusted phone is asked.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import type { MyPhones, OwnPhone, PhoneRequest } from '@/api/phones.schema';
import { authKeys } from '@/api/queryKeys';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import KnownPhones from './KnownPhones';
import { whenLabel } from './whenLabel';

vi.mock('@/api/authService', () => ({
    authApi: { getPhones: vi.fn(), forgetPhone: vi.fn(), answerPhoneRequest: vi.fn() },
}));

function phone(over: Partial<OwnPhone> = {}): OwnPhone {
    return {
        id: 1,
        label: 'Android · Chrome',
        place: 'стіл A-1',
        first_seen_at: '2026-10-20T07:00:00+02:00',
        last_seen_at: '2026-11-01T07:00:00+02:00',
        state: 'trusted',
        trusted_at: '2026-10-20T07:00:00+02:00',
        trusted_word: 'перший вхід',
        revoked_at: null,
        revoked_reason: null,
        is_current: false,
        ...over,
    };
}

const REQUEST: PhoneRequest = {
    request_id: 'req-1',
    worker_id: 7,
    worker_name: 'Коваль Ірина',
    spec_order: 5,
    label: 'iPhone · Safari',
    place: 'стіл B-2',
    asked_at: '2026-11-02T08:00:00+02:00',
};

function Where() {
    const { pathname, state } = useLocation();
    return (
        <>
            <div data-testid="where">{pathname}</div>
            <div data-testid="notice">{(state as { notice?: string } | null)?.notice ?? ''}</div>
        </>
    );
}

function renderPhones(answer: Partial<MyPhones>) {
    vi.mocked(authApi.getPhones).mockResolvedValue({
        status: 'success',
        devices: [],
        requests: [],
        can_answer: true,
        ...answer,
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>
                    <MemoryRouter initialEntries={['/cabinet']}>
                        <KnownPhones />
                        <Where />
                    </MemoryRouter>
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('KnownPhones — the list', () => {
    it('shows the label, both dates and the place', async () => {
        renderPhones({ devices: [phone()] });
        expect(await screen.findByText('Android · Chrome')).toBeInTheDocument();
        expect(screen.getByText(/^Перший вхід:/)).toBeInTheDocument();
        expect(screen.getByText(/^Востаннє:/)).toBeInTheDocument();
        expect(screen.getByText('Де: стіл A-1')).toBeInTheDocument();
        expect(screen.getByText('Підтверджено: перший вхід')).toBeInTheDocument();
    });

    it('an account with no phones draws nothing: management has none', async () => {
        renderPhones({ can_answer: false });
        await waitFor(() => expect(authApi.getPhones).toHaveBeenCalled());
        await waitFor(() => expect(screen.queryByRole('region')).toBeNull());
        expect(screen.queryByText('Телефони')).toBeNull();
    });

    it("a table's session is refused the route and draws nothing", async () => {
        vi.mocked(authApi.getPhones).mockRejectedValue(new ApiError(403, { detail: 'Ні' }));
        const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(
            <QueryClientProvider client={client}>
                <ToastProvider>
                    <ConfirmProvider>
                        <MemoryRouter>
                            <KnownPhones />
                        </MemoryRouter>
                    </ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>,
        );
        await waitFor(() => expect(authApi.getPhones).toHaveBeenCalled());
        await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
        expect(screen.queryByRole('button')).toBeNull();
    });

    it('any other failure is said, with the way to try again', async () => {
        vi.mocked(authApi.getPhones).mockRejectedValue(new ApiError(500, { detail: 'Збій' }));
        const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(
            <QueryClientProvider client={client}>
                <ToastProvider>
                    <ConfirmProvider>
                        <MemoryRouter>
                            <KnownPhones />
                        </MemoryRouter>
                    </ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>,
        );
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Список телефонів не завантажився',
        );
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });

    it('folds the forgotten away, with the reason on the row', async () => {
        renderPhones({
            devices: [
                phone({ id: 1, is_current: true }),
                phone({
                    id: 2,
                    label: 'Старий Samsung',
                    state: 'revoked',
                    revoked_at: '2026-10-30T07:00:00+02:00',
                    revoked_reason: 'Замінено новим телефоном',
                }),
            ],
        });
        const fold = await screen.findByRole('button', { name: /Забуті й відхилені/ });
        expect(screen.queryByText('Старий Samsung')).toBeNull();
        await userEvent.setup().click(fold);
        expect(await screen.findByText('Старий Samsung')).toBeInTheDocument();
        expect(screen.getByText(/^Замінено новим телефоном:/)).toBeInTheDocument();
    });
});

describe('KnownPhones — a refetch that fails', () => {
    it('keeps the list it has, says so once, and offers to read it again', async () => {
        renderPhones({ devices: [phone({ id: 1, is_current: true })] });
        await screen.findByText('Android · Chrome');

        // A refused forget reads the list again, and that read fails too.
        vi.mocked(authApi.getPhones).mockRejectedValue(
            new ApiError(500, { detail: 'Сервер не зміг прочитати телефони' }),
        );
        vi.mocked(authApi.forgetPhone).mockRejectedValue(new ApiError(404, { detail: 'Немає' }));
        const user = userEvent.setup();
        await user.click(screen.getByRole('button', { name: 'Забути пристрій' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Забути пристрій' }));

        expect(
            await screen.findByText('Список не оновився: Сервер не зміг прочитати телефони'),
        ).toBeInTheDocument();
        expect(screen.getByText('Android · Chrome')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Оновити' })).toBeInTheDocument();

        vi.mocked(authApi.getPhones).mockResolvedValue({
            status: 'success',
            devices: [phone({ id: 1, is_current: true })],
            requests: [],
            can_answer: true,
        });
        await user.click(screen.getByRole('button', { name: 'Оновити' }));
        await waitFor(() => expect(screen.queryByText(/Список не оновився/)).toBeNull());
        expect(screen.getByText('Android · Chrome')).toBeInTheDocument();
    });
});

describe('KnownPhones — the chat that stands on a phone («СК-39»)', () => {
    const WARNING =
        "Разом із ним відв'яжеться Telegram - підключити знову можна з телефону, якому система довіряє.";

    it('warns before forgetting the phone the chat stands on, and only that one', async () => {
        renderPhones({
            devices: [
                phone({ id: 1, is_current: true, label: 'Цей' }),
                phone({ id: 2, label: 'Той', binds_telegram: true }),
                phone({ id: 3, label: 'Третій' }),
            ],
        });
        const user = userEvent.setup();
        const bound = (await screen.findByText('Той')).closest('li') as HTMLElement;
        await user.click(within(bound).getByRole('button', { name: 'Забути пристрій' }));
        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent(WARNING);
        await user.click(within(dialog).getByRole('button', { name: 'Скасувати' }));
        await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());

        const other = screen.getByText('Третій').closest('li') as HTMLElement;
        await user.click(within(other).getByRole('button', { name: 'Забути пристрій' }));
        expect(await screen.findByRole('dialog')).not.toHaveTextContent('Telegram');
    });

    it('says the chat went at once, and the profile is read again beside the list', async () => {
        vi.mocked(authApi.forgetPhone).mockResolvedValue({
            status: 'success',
            ended_self: false,
            chat_gone: true,
        });
        const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries');
        renderPhones({
            devices: [
                phone({ id: 1, is_current: true }),
                phone({ id: 2, label: 'Той', binds_telegram: true }),
            ],
        });
        const user = userEvent.setup();
        const bound = (await screen.findByText('Той')).closest('li') as HTMLElement;
        await user.click(within(bound).getByRole('button', { name: 'Забути пристрій' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Забути пристрій' }));

        expect(
            await screen.findByText(
                "«Той» забуто, його сеанси завершено. Telegram відв'язано разом із ним.",
            ),
        ).toBeInTheDocument();
        expect(invalidated).toHaveBeenCalledWith({ queryKey: authKeys.myProfile() });
        expect(invalidated).toHaveBeenCalledWith({ queryKey: authKeys.myPhones() });
        invalidated.mockRestore();
    });

    it('forgetting the phone in hand carries the sentence to the login screen', async () => {
        vi.mocked(authApi.forgetPhone).mockResolvedValue({
            status: 'success',
            ended_self: true,
            chat_gone: true,
        });
        renderPhones({ devices: [phone({ id: 1, is_current: true, binds_telegram: true })] });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: 'Забути пристрій' }));
        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent(WARNING);
        await user.click(within(dialog).getByRole('button', { name: 'Забути пристрій' }));

        await waitFor(() =>
            expect(screen.getByTestId('notice')).toHaveTextContent(
                "Цей телефон забуто - його сеанси завершено. Telegram відв'язано разом із ним.",
            ),
        );
    });

    it('without a chat the sentence stops at the sessions', async () => {
        vi.mocked(authApi.forgetPhone).mockResolvedValue({
            status: 'success',
            ended_self: true,
            chat_gone: false,
        });
        renderPhones({ devices: [phone({ id: 1, is_current: true })] });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: 'Забути пристрій' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Забути пристрій' }));

        await waitFor(() =>
            expect(screen.getByTestId('notice').textContent).toBe(
                'Цей телефон забуто - його сеанси завершено.',
            ),
        );
    });

    it('a replace warns when another phone holds the chat', async () => {
        renderPhones({
            devices: [
                phone({ id: 1, is_current: true }),
                phone({ id: 2, label: 'Той', binds_telegram: true }),
            ],
            requests: [REQUEST],
        });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: 'Замінити телефон' }));
        expect(await screen.findByRole('dialog')).toHaveTextContent(WARNING);
    });

    it('a replace from the anchor itself does not: the chat moves to the new phone', async () => {
        vi.mocked(authApi.answerPhoneRequest).mockResolvedValue({
            status: 'success',
            result: 'trusted',
            replaced: 1,
            ended_self: true,
            chat_gone: false,
        });
        renderPhones({
            devices: [phone({ id: 1, is_current: true, binds_telegram: true })],
            requests: [REQUEST],
        });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: 'Замінити телефон' }));
        const dialog = await screen.findByRole('dialog');
        expect(dialog).not.toHaveTextContent('Telegram');
        await user.click(within(dialog).getByRole('button', { name: 'Замінити телефон' }));

        await waitFor(() =>
            expect(screen.getByTestId('notice').textContent).toBe(
                'Телефон замінено - цей телефон вийшов з акаунта.',
            ),
        );
    });

    it('a replace that took the chat from this phone says so on the way out', async () => {
        vi.mocked(authApi.answerPhoneRequest).mockResolvedValue({
            status: 'success',
            result: 'trusted',
            replaced: 2,
            ended_self: true,
            chat_gone: true,
        });
        renderPhones({
            devices: [
                phone({ id: 1, is_current: true }),
                phone({ id: 2, label: 'Той', binds_telegram: true }),
            ],
            requests: [REQUEST],
        });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: 'Замінити телефон' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Замінити телефон' }));

        await waitFor(() =>
            expect(screen.getByTestId('notice').textContent).toBe(
                "Телефон замінено - цей телефон вийшов з акаунта. Telegram відв'язано разом із ним.",
            ),
        );
    });
});

describe('KnownPhones — «Забути пристрій»', () => {
    it('the confirm names what ends, and only then the phone goes', async () => {
        vi.mocked(authApi.forgetPhone).mockResolvedValue({ status: 'success', ended_self: false });
        renderPhones({
            devices: [phone({ id: 1, is_current: true }), phone({ id: 2, label: 'Другий' })],
        });
        const user = userEvent.setup();
        const row = (await screen.findByText('Другий')).closest('li') as HTMLElement;
        await user.click(within(row).getByRole('button', { name: 'Забути пристрій' }));

        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('Забути «Другий»?');
        expect(dialog).toHaveTextContent('Усі сеанси на цьому телефоні завершаться');
        expect(authApi.forgetPhone).not.toHaveBeenCalled();

        await user.click(within(dialog).getByRole('button', { name: 'Забути пристрій' }));
        await waitFor(() => expect(authApi.forgetPhone).toHaveBeenCalledWith(2));
        expect(await screen.findByText(/«Другий» забуто/)).toBeInTheDocument();
    });

    it('forgetting the only phone says the next one is trusted with no question', async () => {
        renderPhones({ devices: [phone({ id: 1, is_current: true })] });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: 'Забути пристрій' }));
        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('Ви вийдете з акаунта просто зараз');
        expect(dialog).toHaveTextContent('Це ваш єдиний телефон');
    });

    it('forgetting the phone in hand leaves: the cookie went with the answer', async () => {
        vi.mocked(authApi.forgetPhone).mockResolvedValue({ status: 'success', ended_self: true });
        renderPhones({ devices: [phone({ id: 1, is_current: true })] });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: 'Забути пристрій' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Забути пристрій' }));
        await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent(/^\/$/));
    });

    it("a refused forget says the server's sentence and the row stays", async () => {
        vi.mocked(authApi.forgetPhone).mockRejectedValue(
            new ApiError(403, { detail: 'Це можна зробити лише зі знайомого телефону' }),
        );
        renderPhones({ devices: [phone({ id: 1, is_current: true })] });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: 'Забути пристрій' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Забути пристрій' }));

        expect(
            await screen.findByText('Це можна зробити лише зі знайомого телефону'),
        ).toBeInTheDocument();
        expect(screen.getByText('Android · Chrome')).toBeInTheDocument();
        expect(screen.getByTestId('where')).toHaveTextContent('/cabinet');
        // The refusal may mean the list on screen is old: it is read again.
        await waitFor(() => expect(authApi.getPhones).toHaveBeenCalledTimes(2));
    });

    it('off a known phone only the phone in hand may be forgotten, and the screen says why', async () => {
        renderPhones({
            can_answer: false,
            devices: [
                phone({ id: 1, is_current: true, label: 'Цей' }),
                phone({ id: 2, label: 'Інший' }),
            ],
        });
        const other = (await screen.findByText('Інший')).closest('li') as HTMLElement;
        expect(within(other).queryByRole('button')).toBeNull();
        const own = screen.getByText('Цей').closest('li') as HTMLElement;
        expect(within(own).getByRole('button', { name: 'Забути пристрій' })).toBeInTheDocument();
        expect(screen.getByText(/лише зі знайомого/)).toBeInTheDocument();
    });
});

describe('KnownPhones — a phone on probation («СК-35»)', () => {
    const AT = '2026-11-04T16:20:00+02:00';

    it('shows the question and when it can be answered, and no button that would fail', async () => {
        renderPhones({
            can_answer: false,
            can_answer_at: AT,
            requests: [REQUEST],
            devices: [phone({ id: 1, is_current: true, label: 'Цей' }), phone({ id: 2 })],
        });

        const row = (await screen.findByText('Новий телефон просить доступ')).closest(
            'li',
        ) as HTMLElement;
        expect(within(row).getByText('iPhone · Safari, стіл B-2')).toBeInTheDocument();
        expect(
            within(row).getByText(
                `Відповісти з цього телефону можна ${whenLabel(AT)}. Раніше - через керівника.`,
            ),
        ).toBeInTheDocument();
        expect(within(row).queryByRole('button')).toBeNull();
        expect(screen.queryByRole('button', { name: 'Додати другий' })).toBeNull();
    });

    it('says the time instead of «лише зі знайомого», and the phone in hand may still go', async () => {
        renderPhones({
            can_answer: false,
            can_answer_at: AT,
            devices: [
                phone({ id: 1, is_current: true, label: 'Цей' }),
                phone({ id: 2, label: 'Інший' }),
            ],
        });

        expect(await screen.findByText(new RegExp(`довірений лише сьогодні`))).toHaveTextContent(
            whenLabel(AT),
        );
        expect(screen.queryByText(/лише зі знайомого/)).toBeNull();
        const other = screen.getByText('Інший').closest('li') as HTMLElement;
        expect(within(other).queryByRole('button')).toBeNull();
        const own = screen.getByText('Цей').closest('li') as HTMLElement;
        expect(within(own).getByRole('button', { name: 'Забути пристрій' })).toBeInTheDocument();
    });

    it('the buttons come back once the server stops naming a time', async () => {
        renderPhones({ can_answer: true, can_answer_at: null, requests: [REQUEST] });

        expect(await screen.findByRole('button', { name: 'Додати другий' })).toBeInTheDocument();
    });
});

describe('KnownPhones — «Новий телефон просить доступ»', () => {
    it('offers replace as the primary answer, add, and no', async () => {
        renderPhones({ devices: [phone({ is_current: true })], requests: [REQUEST] });
        expect(await screen.findByText('Новий телефон просить доступ')).toBeInTheDocument();
        expect(screen.getByText('iPhone · Safari, стіл B-2')).toBeInTheDocument();
        const buttons = within(screen.getByText('iPhone · Safari, стіл B-2').closest('li')!)
            .getAllByRole('button')
            .map((button) => button.textContent);
        expect(buttons).toEqual(['Замінити телефон', 'Додати другий', 'Ні, це не я']);
    });

    it('«Додати другий» answers at once and the list is read again', async () => {
        vi.mocked(authApi.answerPhoneRequest).mockResolvedValue({
            status: 'success',
            result: 'trusted',
            replaced: 0,
            ended_self: false,
        });
        renderPhones({ devices: [phone({ is_current: true })], requests: [REQUEST] });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: 'Додати другий' }));
        await waitFor(() =>
            expect(authApi.answerPhoneRequest).toHaveBeenCalledWith('req-1', 'add'),
        );
        expect(await screen.findByText(/працюють обидва/)).toBeInTheDocument();
        await waitFor(() => expect(authApi.getPhones).toHaveBeenCalledTimes(2));
    });

    it('«Замінити телефон» names what ends, and from this phone it leaves', async () => {
        vi.mocked(authApi.answerPhoneRequest).mockResolvedValue({
            status: 'success',
            result: 'trusted',
            replaced: 1,
            ended_self: true,
        });
        renderPhones({ devices: [phone({ is_current: true })], requests: [REQUEST] });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: 'Замінити телефон' }));

        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('Працюватиме лише «iPhone · Safari»');
        expect(dialog).toHaveTextContent('Цей телефон і всі інші ваші телефони вийдуть з акаунта');
        expect(authApi.answerPhoneRequest).not.toHaveBeenCalled();

        await user.click(within(dialog).getByRole('button', { name: 'Замінити телефон' }));
        await waitFor(() =>
            expect(authApi.answerPhoneRequest).toHaveBeenCalledWith('req-1', 'replace'),
        );
        await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent(/^\/$/));
    });

    it("a refused answer says the server's sentence and nothing else changes", async () => {
        vi.mocked(authApi.answerPhoneRequest).mockRejectedValue(
            new ApiError(404, { detail: 'Запит застарів - людина має відсканувати код ще раз' }),
        );
        renderPhones({ devices: [phone({ is_current: true })], requests: [REQUEST] });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: 'Ні, це не я' }));
        expect(
            await screen.findByText('Запит застарів - людина має відсканувати код ще раз'),
        ).toBeInTheDocument();
        expect(screen.queryByText(/Вхід з нового телефону відхилено/)).toBeNull();
        expect(screen.getByTestId('where')).toHaveTextContent('/cabinet');
    });
});
