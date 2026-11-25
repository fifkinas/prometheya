import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import OrderForm from './OrderForm';
import { CHECK_DELAY_MS } from './press';
import { ApiError, NetworkError } from '@/api/client';
import { ordersApi, type OrderArticle, type OrderCheck } from '@/api/orders.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { orderArticle, orderDetail, orderItem, stockAnswer, stockLine } from '@/test/orders';

/**
 * «Нове замовлення» / «Виправити» after «У-9a» (P-167, layout A).
 *
 * What is pinned: the entry is «type, Enter, type, Enter»; the plant is asked
 * 600 ms after the last change and its answer — the shelf, the date, the
 * queue — stands before the press; the press says what it places and only
 * the danger press on a short shelf sends `acknowledge_short`; one form, one
 * token; a refusal stands at the field or the line the server names.
 */

vi.mock('@/api/orders.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/orders.api')>();
    return {
        ...actual,
        ordersApi: {
            list: vi.fn(),
            get: vi.fn(),
            articles: vi.fn(),
            customers: vi.fn(),
            checkStock: vi.fn(),
            setShortage: vi.fn(),
            place: vi.fn(),
            correct: vi.fn(),
            cancel: vi.fn(),
            ship: vi.fn(),
            attach: vi.fn(),
            download: vi.fn(),
            removeFile: vi.fn(),
        },
    };
});

/** The articles of the owner's picture A2, by the repository's real names. */
const A = (id: number, name: string, cell: string | null, maker: string | null, dn: string) =>
    orderArticle({ id, name, display_name: dn, cell_code: cell, manufacturer: maker });
const ARTICLES: OrderArticle[] = [
    A(1, 'PRO-3S6P-21700-50S-01', '50S', 'Samsung', 'Акумулятор 3S6P'),
    A(2, 'PRO-6S3P-21700-EVE50E-01', 'EVE50E', 'EVE', 'Акумулятор 6S3P'),
    A(3, 'PRO-3S4P-21700-EVE50PL-C01', 'EVE50PL', 'EVE', 'Акумулятор 3S4P'),
    A(4, 'PRO-13S4P-21700-EVE50E-01', 'EVE50E', 'EVE', 'Акумулятор 13S4P'),
    A(5, 'PRO-3S4P-21700-EVE50E-01', 'EVE50E', 'EVE', 'Акумулятор 3S4P'),
    A(6, 'PRO-3S9P-21700-EVE50E-01', 'EVE50E', 'EVE', 'Акумулятор 3S9P'),
    A(7, 'PRO-8S4P-21700-P42A-01', 'P42A', 'Molicel', 'Акумулятор 8S4P'),
];

function estimate(at: string, clean: string | null = null) {
    return {
        state: 'estimate' as const,
        days: 9,
        hours: 4,
        at,
        bottleneck: 'soldered' as const,
        stages: [],
        articles: [],
        ahead: [38, 40],
        ...(clean === null ? {} : { clean_due: clean }),
    };
}

function answer(overrides: Partial<OrderCheck> = {}): OrderCheck {
    return {
        ...stockAnswer(),
        eta: estimate('2026-12-12'),
        queue: { ahead: [38, 40], late: [] },
        ...overrides,
    };
}

const SHORT: Partial<OrderCheck> = {
    status: 'short',
    lines: [stockLine({ name: 'Комірка EVE 50E', needed: 32400, in_stock: 21000, short: 11400 })],
    short_words: 'Комірка EVE 50E',
    sentence: 'Не вистачає: Комірка EVE 50E — 11 400 шт',
};

function renderForm(props: Partial<Parameters<typeof OrderForm>[0]> = {}) {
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
    const onSaved = vi.fn();
    const onCancel = vi.fn();
    render(<OrderForm onSaved={onSaved} onCancel={onCancel} {...props} />, { wrapper });
    return { onSaved, onCancel };
}

type User = ReturnType<typeof userEvent.setup>;

const search = () => screen.findByRole('combobox', { name: 'Пошук виробу' });
const quantityOf = (article: string) =>
    screen.getByRole('textbox', { name: `Кількість, шт — ${article}` });

/** «type, Enter, type, Enter» — one line. */
async function addLine(user: User, text: string, article: string, qty: string) {
    await user.click(await search());
    await user.keyboard(text);
    await user.keyboard('{Enter}');
    await waitFor(() => expect(quantityOf(article)).toHaveFocus());
    await user.keyboard(qty);
    await user.keyboard('{Enter}');
}

describe('OrderForm', () => {
    beforeEach(() => {
        vi.mocked(ordersApi.articles).mockResolvedValue(ARTICLES);
        vi.mocked(ordersApi.customers).mockResolvedValue(['ТОВ «Дніпро-Енерго»']);
        vi.mocked(ordersApi.place).mockReset();
        vi.mocked(ordersApi.correct).mockReset();
        vi.mocked(ordersApi.attach).mockReset();
        vi.mocked(ordersApi.get).mockReset();
        vi.mocked(ordersApi.checkStock).mockReset();
        vi.mocked(ordersApi.checkStock).mockResolvedValue(answer());
    });

    afterEach(() => {
        vi.useRealTimers();
    });

    it('lists the matches of «3s» in the order of picture A2', async () => {
        const user = userEvent.setup();
        renderForm();
        await addLine(user, 'PRO-3S6P', 'PRO-3S6P-21700-50S-01', '1500');
        await user.keyboard('3s');

        const options = within(screen.getByRole('listbox')).getAllByRole('option');
        expect(options.map((o) => o.textContent)).toEqual([
            expect.stringContaining('PRO-3S4P-21700-EVE50E-01'),
            expect.stringContaining('PRO-3S4P-21700-EVE50PL-C01'),
            expect.stringContaining('PRO-3S6P-21700-50S-01'),
            expect.stringContaining('PRO-3S9P-21700-EVE50E-01'),
            expect.stringContaining('PRO-13S4P-21700-EVE50E-01'),
        ]);
        expect(options[0]).toHaveAttribute('aria-selected', 'true');
        expect(options[2]).toHaveTextContent('уже в замовленні · Enter — до кількості');
        // The code is the sans face at 600, as `bn()` draws it, never monospace.
        const [first] = options;
        if (!first) throw new Error('the list of matches is empty');
        const code = within(first).getByText('PRO-3S4P-21700-EVE50E-01');
        expect(code.closest('.font-mono')).toBeNull();
        expect(code.parentElement).toHaveClass('font-semibold');
    });

    it('Enter adds a line and lands in its quantity; Enter there returns to the search, cleared', async () => {
        const user = userEvent.setup();
        renderForm();
        await user.click(await search());
        await user.keyboard('eve50pl{Enter}');

        const qty = quantityOf('PRO-3S4P-21700-EVE50PL-C01');
        await waitFor(() => expect(qty).toHaveFocus());
        await user.keyboard('2700');
        // Grouped as typed, through the product's own number format.
        expect(qty).toHaveValue('2 700');
        await user.keyboard('{Enter}');

        const field = await search();
        await waitFor(() => expect(field).toHaveFocus());
        expect(field).toHaveValue('');
        expect(screen.getByText(/^Разом: 1 виріб · 2\s700 шт$/)).toBeInTheDocument();
    });

    it('an article already in the order takes the focus to its line, not a second line', async () => {
        const user = userEvent.setup();
        renderForm();
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '400');
        await user.keyboard('eve50pl');
        expect(screen.getByRole('option', { name: /уже в замовленні/ })).toBeInTheDocument();
        await user.keyboard('{Enter}');

        await waitFor(() => expect(quantityOf('PRO-3S4P-21700-EVE50PL-C01')).toHaveFocus());
        expect(screen.getAllByRole('textbox', { name: /^Кількість, шт/ })).toHaveLength(1);
    });

    it('says what to do before any line, and the press is inactive with its reason', () => {
        renderForm();
        expect(
            screen.getByText(
                'Додайте виріб і кількість — завод одразу відповість, чи вистачає складу і коли буде готово.',
            ),
        ).toBeInTheDocument();
        const press = screen.getByRole('button', { name: 'Розмістити замовлення' });
        expect(press).toBeDisabled();
        expect(press).toHaveAccessibleDescription(
            'Додайте виріб — тоді замовлення можна розмістити.',
        );
        expect(
            screen.getByText(
                'Після розміщення завод отримає замовлення в Telegram і побачить його в цьому розділі.',
            ),
        ).toBeInTheDocument();
    });

    it('asks the plant 600 ms after the last change and says «Очікуйте» meanwhile', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
        let release: (value: OrderCheck) => void = () => undefined;
        vi.mocked(ordersApi.checkStock).mockImplementation(
            () => new Promise<OrderCheck>((resolve) => (release = resolve)),
        );
        renderForm();
        await user.click(await search());
        await user.keyboard('eve50pl{Enter}');
        await waitFor(() => expect(quantityOf('PRO-3S4P-21700-EVE50PL-C01')).toHaveFocus());
        await user.keyboard('27');
        act(() => {
            vi.advanceTimersByTime(CHECK_DELAY_MS - 100);
        });
        await user.keyboard('00');
        act(() => {
            vi.advanceTimersByTime(CHECK_DELAY_MS - 100);
        });
        expect(ordersApi.checkStock).not.toHaveBeenCalled();
        expect(
            screen.getByText('Очікуйте — рахуємо комплектуючі й перевіряємо склад…'),
        ).toBeInTheDocument();

        act(() => {
            vi.advanceTimersByTime(150);
        });
        await waitFor(() => expect(ordersApi.checkStock).toHaveBeenCalledTimes(1));
        expect(vi.mocked(ordersApi.checkStock).mock.calls[0]?.[0]).toEqual([
            { battery_id: 3, quantity: 2700 },
        ]);
        act(() => {
            release(answer());
        });
        expect(await screen.findByText('Перед ним у черзі: № 38, № 40')).toBeInTheDocument();
    });

    it('a short shelf turns the press into the danger one, and only it sends the flag', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.checkStock).mockResolvedValue(answer(SHORT));
        vi.mocked(ordersApi.place).mockResolvedValue(orderDetail({ id: 41 }));
        const { onSaved } = renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');

        const press = await screen.findByRole('button', {
            name: /^Розмістити попри нестачу: 2\s700 шт$/,
        });
        // Something is short: the table is open by itself.
        expect(screen.getByRole('button', { name: 'Сховати залишки' })).toBeInTheDocument();
        await user.click(press);

        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(41, []));
        expect(vi.mocked(ordersApi.place).mock.calls[0]?.[1]).toBe(true);
    });

    it('a press while the answer is computing waits for it and stops once on a short one', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.checkStock).mockResolvedValue(answer(SHORT));
        renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await user.click(await search());
        await user.keyboard('eve50pl{Enter}');
        await waitFor(() => expect(quantityOf('PRO-3S4P-21700-EVE50PL-C01')).toHaveFocus());
        await user.keyboard('2700');
        // Pressed at once, inside the 600 ms.
        await user.click(screen.getByRole('button', { name: /^Розмістити замовлення/ }));

        expect(
            await screen.findByRole('button', { name: /^Розмістити попри нестачу/ }),
        ).toBeInTheDocument();
        expect(ordersApi.place).not.toHaveBeenCalled();
    });

    it('a clean answer: the press names the pieces and the term, and the flag is false', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.place).mockResolvedValue(orderDetail({ id: 40 }));
        const { onSaved } = renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        await user.type(screen.getByLabelText('Термін'), '2026-12-14');

        const press = await screen.findByRole('button', {
            name: /^Розмістити замовлення: 2\s700 шт до 14\.12$/,
        });
        expect(await screen.findByText('Складу вистачає')).toBeInTheDocument();
        // The shelf is enough: the table stays folded.
        expect(screen.getByRole('button', { name: 'Показати залишки' })).toBeInTheDocument();
        expect(screen.queryByRole('table')).not.toBeInTheDocument();
        await user.click(press);

        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(40, []));
        const [draft, acknowledge] = vi.mocked(ordersApi.place).mock.calls[0] ?? [];
        expect(acknowledge).toBe(false);
        expect(draft).toMatchObject({
            customer: 'ТОВ «Дніпро-Енерго»',
            due_date: '2026-12-14',
            items: [{ battery_id: 3, quantity: 2700 }],
        });
    });

    it('the press repeats «До … завод не встигне.» above itself, in the warning tone', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.checkStock).mockResolvedValue(
            answer({ eta: estimate('2026-12-12', '2026-12-12') }),
        );
        renderForm();
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        await user.type(screen.getByLabelText('Термін'), '2026-12-01');

        const line = await screen.findByText('До 01.12 завод не встигне.');
        expect(line).toHaveAttribute('role', 'status');
        expect(line).toHaveClass('bg-warning/10');
        const press = screen.getByRole('button', { name: /^Розмістити/ });
        expect(line.compareDocumentPosition(press) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    it('the press names the one order this term pushes late', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.checkStock).mockResolvedValue(
            answer({
                eta: estimate('2026-12-12', '2026-12-15'),
                queue: {
                    ahead: [38],
                    late: [{ id: 40, at: '2026-12-12', due_date: '2026-12-11' }],
                },
            }),
        );
        renderForm();
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        await user.type(screen.getByLabelText('Термін'), '2026-12-14');

        expect(
            await screen.findByText('Через цей термін запізниться замовлення № 40.'),
        ).toHaveAttribute('role', 'status');
    });

    it('the press names every order this term pushes late', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.checkStock).mockResolvedValue(
            answer({
                eta: estimate('2026-12-12', '2026-12-15'),
                queue: {
                    ahead: [38],
                    late: [
                        { id: 40, at: '2026-12-12', due_date: '2026-12-11' },
                        { id: 41, at: '2026-12-13', due_date: '2026-12-12' },
                    ],
                },
            }),
        );
        renderForm();
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        await user.type(screen.getByLabelText('Термін'), '2026-12-14');

        expect(
            await screen.findByText('Через цей термін запізняться замовлення: № 40, № 41.'),
        ).toHaveAttribute('role', 'status');
    });

    it('«Поставити термін» writes the date, asks again, and leaves no warning — at the press neither', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.checkStock).mockImplementation((_items, context) =>
            Promise.resolve(
                context?.due_date === '2026-12-12'
                    ? answer({ eta: estimate('2026-12-12') })
                    : answer({ eta: estimate('2026-12-12', '2026-12-12') }),
            ),
        );
        renderForm();
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        await user.type(screen.getByLabelText('Термін'), '2026-12-01');

        expect(await screen.findByText('До 01.12 завод не встигне.')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Поставити термін 12.12' }));

        expect(screen.getByLabelText('Термін')).toHaveValue('2026-12-12');
        expect(
            await screen.findByText(/Завод закінчить це замовлення ≈ 12\.12/),
        ).toBeInTheDocument();
        expect(screen.queryByText(/не встигне/)).not.toBeInTheDocument();
        expect(screen.queryByText(/Найближчий термін без запізнень/)).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Поставити термін/ })).not.toBeInTheDocument();
    });

    it('an unfilled quantity stops the press, sends nothing and marks the line', async () => {
        const user = userEvent.setup();
        renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await user.click(await search());
        await user.keyboard('eve50pl{Enter}');
        await waitFor(() => expect(quantityOf('PRO-3S4P-21700-EVE50PL-C01')).toHaveFocus());
        await user.click(screen.getByRole('button', { name: /^Розмістити/ }));

        expect(await screen.findByText('Не вказано кількість')).toBeInTheDocument();
        await waitFor(() => expect(quantityOf('PRO-3S4P-21700-EVE50PL-C01')).toHaveFocus());
        expect(ordersApi.place).not.toHaveBeenCalled();
        expect(ordersApi.checkStock).not.toHaveBeenCalled();
    });

    it('keeps one token across a retry and mints a new one after a success', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.place)
            .mockRejectedValueOnce(new NetworkError('Немає зв’язку з сервером.'))
            .mockResolvedValue(orderDetail({ id: 43 }));
        const { onSaved } = renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        const press = () => screen.findByRole('button', { name: /^Розмістити замовлення: / });

        await user.click(await press());
        await waitFor(() => expect(ordersApi.place).toHaveBeenCalledTimes(1));
        await user.click(await press());
        await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
        await user.click(await press());
        await waitFor(() => expect(ordersApi.place).toHaveBeenCalledTimes(3));

        const tokens = vi.mocked(ordersApi.place).mock.calls.map(([draft]) => draft.client_token);
        expect(tokens[0]).toMatch(/^[0-9a-f-]{36}$/);
        expect(tokens[1]).toBe(tokens[0]);
        expect(tokens[2]).not.toBe(tokens[0]);
    });

    it('a refusal with `where` stands at its line and the page goes there, never smoothly', async () => {
        const user = userEvent.setup();
        const scroll = vi.fn();
        Element.prototype.scrollIntoView = scroll;
        vi.mocked(ordersApi.place).mockRejectedValue(
            new ApiError(422, {
                detail: 'Кількість — від 1 до 100 000 шт.',
                where: { field: 'items', battery_id: 3 },
            }),
        );
        renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        await user.click(await screen.findByRole('button', { name: /^Розмістити замовлення: / }));

        const line = document.getElementById('order-form-line-3');
        if (!line) throw new Error('the line carries no refusal anchor');
        expect(
            await within(line).findByText('Кількість — від 1 до 100 000 шт.'),
        ).toBeInTheDocument();
        await waitFor(() => expect(scroll).toHaveBeenCalledWith({ block: 'center' }));
    });

    it('a refusal without `where` stands above the press, and a failed check offers to ask again', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.checkStock)
            .mockRejectedValueOnce(new NetworkError('Немає зв’язку з сервером.'))
            .mockResolvedValue(answer());
        vi.mocked(ordersApi.place).mockRejectedValue(
            new ApiError(409, { detail: 'Це замовлення вже розміщено — № 44.' }),
        );
        renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');

        await user.click(await screen.findByRole('button', { name: 'Запитати ще раз' }));
        await user.click(await screen.findByRole('button', { name: /^Розмістити замовлення: / }));
        expect(await screen.findByText('Це замовлення вже розміщено — № 44.')).toBeInTheDocument();
    });

    it('«Виправити» sends `order_id` with the check, keeps the made floor and carries the explanation', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.get).mockResolvedValue(
            orderDetail({
                id: 12,
                items: [
                    orderItem({
                        battery_id: 3,
                        article: 'PRO-3S4P-21700-EVE50PL-C01',
                        quantity: 1500,
                        made: 600,
                    }),
                ],
            }),
        );
        vi.mocked(ordersApi.correct).mockResolvedValue(orderDetail({ id: 12 }));
        const { onSaved } = renderForm({ orderId: 12 });

        expect(
            await screen.findByText(/уже виготовлено 600 — менше вказати не можна/),
        ).toBeInTheDocument();
        expect(screen.queryByRole('region', { name: 'Файли' })).not.toBeInTheDocument();
        await waitFor(() => expect(ordersApi.checkStock).toHaveBeenCalled());
        expect(vi.mocked(ordersApi.checkStock).mock.calls[0]?.[1]).toMatchObject({ order_id: 12 });

        await user.type(screen.getByLabelText('Пояснення до зміни'), 'Замовник додав партію');
        await user.click(screen.getByRole('button', { name: 'Зберегти зміни' }));
        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(12, []));
        expect(vi.mocked(ordersApi.correct).mock.calls[0]?.[1]).toMatchObject({
            change_note: 'Замовник додав партію',
            items: [{ battery_id: 3, quantity: 1500 }],
        });
    });

    it('takes the focus into the search on open where the pointer is fine', async () => {
        const original = window.matchMedia;
        window.matchMedia = vi.fn((query: string) => ({
            matches: query === '(pointer: fine)',
            media: query,
            onchange: null,
            addListener: vi.fn(),
            removeListener: vi.fn(),
            addEventListener: vi.fn(),
            removeEventListener: vi.fn(),
            dispatchEvent: vi.fn(),
        }));
        try {
            renderForm();
            await waitFor(async () => expect(await search()).toHaveFocus());
        } finally {
            window.matchMedia = original;
        }
    });
});
