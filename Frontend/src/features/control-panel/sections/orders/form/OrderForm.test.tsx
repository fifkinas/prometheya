import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import OrderForm from './OrderForm';
import { CHECK_DELAY_MS } from './press';
import { ApiError, NetworkError } from '@/api/client';
import { FULL_LINE, ordersApi, type OrderArticle, type OrderCheck } from '@/api/orders.api';
import { foremanKeys } from '@/api/queryKeys';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { orderArticle, orderDetail, orderItem, stockAnswer, stockLine } from '@/test/orders';
import { sentence } from '@/test/text';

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
    // The signed-in card whose draft this browser keeps (a test person).
    queryClient.setQueryData(foremanKeys.session(), { status: 'success', worker_pk: 7 });
    const onSaved = vi.fn();
    const onCancel = vi.fn();
    const view = render(<OrderForm onSaved={onSaved} onCancel={onCancel} {...props} />, {
        wrapper,
    });
    /** The same form drawn again with new props, as a parent's late query would. */
    const rerender = (next: Partial<Parameters<typeof OrderForm>[0]>) =>
        view.rerender(<OrderForm onSaved={onSaved} onCancel={onCancel} {...next} />);
    return { onSaved, onCancel, unmount: view.unmount, rerender };
}

type User = ReturnType<typeof userEvent.setup>;

const search = () => screen.findByRole('combobox', { name: 'Пошук виробу' });

/** «Термін» is typed as «дд.мм.рррр» and read on leaving the field (D14). */
async function typeTerm(user: User, text: string) {
    await user.type(screen.getByLabelText('Термін'), text);
    await user.tab();
}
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
        window.localStorage.clear();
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
        expect(
            await screen.findByText(sentence('Перед ним у черзі: № 38, № 40')),
        ).toBeInTheDocument();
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
        await typeTerm(user, '14.12.2026');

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
        await typeTerm(user, '01.12.2026');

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
        await typeTerm(user, '14.12.2026');

        expect(
            await screen.findByText(sentence('Через цей термін запізниться замовлення № 40.')),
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
        await typeTerm(user, '14.12.2026');

        expect(
            await screen.findByText(
                sentence('Через цей термін запізняться замовлення: № 40, № 41.'),
            ),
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
        await typeTerm(user, '01.12.2026');

        expect(await screen.findByText('До 01.12 завод не встигне.')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Поставити термін 12.12' }));

        expect(screen.getByLabelText('Термін')).toHaveValue('12.12.2026');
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

const DRAFT_KEY = 'orders:draft:7';
const storedDraft = () =>
    JSON.parse(window.localStorage.getItem(DRAFT_KEY) ?? 'null') as {
        lines: { battery_id: number; quantity: string }[];
        note: string;
        token: string;
        files: number;
    } | null;

/** A draft as the form writes it, `daysAgo` days old. */
function seedDraft(overrides: Record<string, unknown> = {}, daysAgo = 0) {
    window.localStorage.setItem(
        DRAFT_KEY,
        JSON.stringify({
            customer: 'Замовник А',
            external_number: '4471-К',
            due: '2026-12-12',
            note: '',
            lines: [
                {
                    battery_id: 3,
                    article: 'PRO-3S4P-21700-EVE50PL-C01',
                    display_name: 'Акумулятор 3S4P',
                    color: null,
                    media: null,
                    quantity: '400',
                    made: 0,
                },
            ],
            token: '11111111-2222-4333-8444-555555555555',
            files: 0,
            saved_at: new Date(Date.now() - daysAgo * 24 * 60 * 60 * 1000).toISOString(),
            ...overrides,
        }),
    );
}

/** The draft's row: «Чернетка від …» and «Почати з чистого» in one `DotRow`. */
const draftLine = async () => {
    const when = await screen.findByText(/^Чернетка від \d{2}\.\d{2} \d{2}:\d{2}$/);
    const row = when.closest('.dot-row');
    expect(row).not.toBeNull();
    return row as HTMLElement;
};

describe('OrderForm — nothing typed is lost (D7, D8, D6, D14)', () => {
    beforeEach(() => {
        window.localStorage.clear();
        vi.restoreAllMocks();
        vi.mocked(ordersApi.articles).mockResolvedValue(ARTICLES);
        vi.mocked(ordersApi.customers).mockResolvedValue(['Замовник А']);
        vi.mocked(ordersApi.place).mockReset();
        vi.mocked(ordersApi.attach).mockReset();
        vi.mocked(ordersApi.checkStock).mockReset();
        vi.mocked(ordersApi.checkStock).mockResolvedValue(answer());
    });

    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('writes every change, restores it after a reload and places it with the first token', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.place).mockResolvedValue(orderDetail({ id: 45 }));
        const first = renderForm({ lastCustomer: 'Замовник А' });
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        await user.type(screen.getByLabelText('Примітка'), 'Доставка на склад');
        const written = storedDraft();
        expect(written?.lines).toEqual([
            expect.objectContaining({ battery_id: 3, quantity: expect.stringMatching(/^2\s700$/) }),
        ]);
        expect(written?.note).toBe('Доставка на склад');
        expect(written?.token).toMatch(/^[0-9a-f-]{36}$/);

        first.unmount();
        const { onSaved } = renderForm({ lastCustomer: 'Замовник А' });
        expect(await draftLine()).toHaveTextContent('Почати з чистого');
        expect(quantityOf('PRO-3S4P-21700-EVE50PL-C01')).toHaveValue(written?.lines[0]?.quantity);
        expect(screen.getByLabelText('Примітка')).toHaveValue('Доставка на склад');

        await user.click(await screen.findByRole('button', { name: /^Розмістити замовлення: / }));
        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(45, []));
        expect(vi.mocked(ordersApi.place).mock.calls[0]?.[0].client_token).toBe(written?.token);
        expect(window.localStorage.getItem(DRAFT_KEY)).toBeNull();
    });

    it('keeps the draft after a refusal', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.place).mockRejectedValue(
            new ApiError(422, {
                detail: 'Замовник — обов’язкове поле',
                where: { field: 'customer' },
            }),
        );
        renderForm({ lastCustomer: 'Замовник А' });
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        await user.click(await screen.findByRole('button', { name: /^Розмістити замовлення: / }));
        expect(await screen.findByText('Замовник — обов’язкове поле')).toBeInTheDocument();
        expect(storedDraft()?.lines).toHaveLength(1);
    });

    it('«Почати з чистого» clears the draft and starts over with a new token', async () => {
        const user = userEvent.setup();
        seedDraft();
        vi.mocked(ordersApi.place).mockResolvedValue(orderDetail({ id: 46 }));
        renderForm({ lastCustomer: 'Замовник А' });
        await draftLine();
        expect(screen.getByLabelText('Термін')).toHaveValue('12.12.2026');
        await user.click(screen.getByRole('button', { name: 'Почати з чистого' }));

        expect(screen.queryByText(/^Чернетка від/)).toBeNull();
        expect(screen.getByLabelText('Термін')).toHaveValue('');
        expect(screen.getByLabelText('Номер замовлення у замовника')).toHaveValue('');
        expect(screen.queryByRole('textbox', { name: /^Кількість, шт/ })).toBeNull();
        expect(window.localStorage.getItem(DRAFT_KEY)).toBeNull();

        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '100');
        await user.click(await screen.findByRole('button', { name: /^Розмістити замовлення: / }));
        await waitFor(() => expect(ordersApi.place).toHaveBeenCalledTimes(1));
        expect(vi.mocked(ordersApi.place).mock.calls[0]?.[0].client_token).not.toBe(
            '11111111-2222-4333-8444-555555555555',
        );
    });

    it('a last customer that arrives after the form opened fills the field and saves no draft', async () => {
        // The orders list is still on its way when «Нове замовлення» opens:
        // the parent hands an empty last customer, then the real one.
        const user = userEvent.setup();
        const { rerender } = renderForm({ lastCustomer: '' });
        await search();
        rerender({ lastCustomer: 'Замовник А' });

        // Let every effect of the late default run before reading the store.
        await act(async () => {
            await Promise.resolve();
        });
        expect(window.localStorage.getItem(DRAFT_KEY)).toBeNull();
        expect(screen.getByLabelText('Замовник')).toHaveValue('Замовник А');

        // What the person types is theirs, and a later default leaves it be.
        await user.clear(screen.getByLabelText('Замовник'));
        await user.type(screen.getByLabelText('Замовник'), 'Замовник Б');
        await waitFor(() =>
            expect(JSON.parse(window.localStorage.getItem(DRAFT_KEY) ?? 'null')).toMatchObject({
                customer: 'Замовник Б',
            }),
        );
        rerender({ lastCustomer: 'Замовник В' });
        expect(screen.getByLabelText('Замовник')).toHaveValue('Замовник Б');
    });

    it('says the files must be chosen again when the lost draft had some', async () => {
        seedDraft({ files: 2 });
        renderForm({ lastCustomer: 'Замовник А' });
        expect(await screen.findByText('Файли доведеться вибрати знову')).toBeInTheDocument();
    });

    it('drops a draft older than 14 days on read', async () => {
        seedDraft({}, 15);
        renderForm({ lastCustomer: 'Замовник А' });
        await search();
        expect(screen.queryByText(/^Чернетка від/)).toBeNull();
        expect(screen.queryByRole('textbox', { name: /^Кількість, шт/ })).toBeNull();
        expect(window.localStorage.getItem(DRAFT_KEY)).toBeNull();
    });

    it('skips a line whose card is no longer active, and names it', async () => {
        seedDraft({
            lines: [
                {
                    battery_id: 99,
                    article: 'PRO-3S2P-18650-OLD-01',
                    display_name: null,
                    color: null,
                    media: null,
                    quantity: '50',
                    made: 0,
                },
                {
                    battery_id: 3,
                    article: 'PRO-3S4P-21700-EVE50PL-C01',
                    display_name: null,
                    color: null,
                    media: null,
                    quantity: '400',
                    made: 0,
                },
            ],
        });
        renderForm({ lastCustomer: 'Замовник А' });
        expect(
            await screen.findByText(
                'PRO-3S2P-18650-OLD-01 більше не замовляється — рядок пропущено',
            ),
        ).toBeInTheDocument();
        expect(quantityOf('PRO-3S4P-21700-EVE50PL-C01')).toHaveValue('400');
        expect(screen.getAllByRole('textbox', { name: /^Кількість, шт/ })).toHaveLength(1);
        await waitFor(() =>
            expect(vi.mocked(ordersApi.checkStock).mock.calls.at(-1)?.[0]).toEqual([
                { battery_id: 3, quantity: 400 },
            ]),
        );
    });

    it('a store that refuses: the form still places, and says the draft is not kept', async () => {
        const user = userEvent.setup();
        vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
            throw new DOMException('denied', 'SecurityError');
        });
        vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
            throw new DOMException('full', 'QuotaExceededError');
        });
        vi.mocked(ordersApi.place).mockResolvedValue(orderDetail({ id: 47 }));
        const { onSaved } = renderForm({ lastCustomer: 'Замовник А' });
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        expect(
            await screen.findByText(
                'Браузер не дає зберегти чернетку: якщо закрити сторінку, набране зникне.',
            ),
        ).toBeInTheDocument();
        await user.click(await screen.findByRole('button', { name: /^Розмістити замовлення: / }));
        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(47, []));
    });

    it('«Виправити» keeps no draft', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.get).mockResolvedValue(
            orderDetail({
                id: 12,
                items: [orderItem({ battery_id: 3, article: 'PRO-3S4P-21700-EVE50PL-C01' })],
            }),
        );
        renderForm({ orderId: 12 });
        await user.type(await screen.findByLabelText('Примітка'), ' ще');
        expect(window.localStorage.getItem(DRAFT_KEY)).toBeNull();
    });

    it('«Повторити» brings the customer and the lines, empties the three fields and skips a retired card', async () => {
        seedDraft({ note: 'стара чернетка' });
        renderForm({
            lastCustomer: 'Замовник А',
            repeat: orderDetail({
                id: 41,
                customer: 'Замовник Б',
                external_number: '4471-К',
                due_date: '2026-12-12',
                note: 'Доставка на склад замовника',
                items: [
                    orderItem({
                        battery_id: 3,
                        article: 'PRO-3S4P-21700-EVE50PL-C01',
                        quantity: 400,
                    }),
                    orderItem({ battery_id: 99, article: 'PRO-3S2P-18650-OLD-01', quantity: 50 }),
                ],
            }),
        });
        expect(
            await screen.findByText(
                'PRO-3S2P-18650-OLD-01 більше не замовляється — рядок пропущено',
            ),
        ).toBeInTheDocument();
        expect(screen.getByLabelText('Замовник')).toHaveValue('Замовник Б');
        expect(screen.getByLabelText('Номер замовлення у замовника')).toHaveValue('');
        expect(screen.getByLabelText('Термін')).toHaveValue('');
        expect(screen.getByLabelText('Примітка')).toHaveValue('');
        expect(quantityOf('PRO-3S4P-21700-EVE50PL-C01')).toHaveValue('400');
        expect(screen.queryByText(/^Чернетка від/)).toBeNull();
        // «Замінити її цим замовленням»: the kept draft is this order now.
        await waitFor(() => expect(storedDraft()?.note).toBe(''));
        expect(storedDraft()?.lines).toEqual([expect.objectContaining({ battery_id: 3 })]);
    });

    it('every chosen file is a row with its own kind: the first PDF is the invoice, the rest other', async () => {
        const user = userEvent.setup();
        renderForm({ lastCustomer: 'Замовник А' });
        const input = await screen.findByLabelText('Файли до замовлення');
        await user.upload(input, [
            new File(['a'], 'Схема-упаковки.xlsx', {
                type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            }),
            new File(['b'], 'Накладна-4471-К.pdf', { type: 'application/pdf' }),
            new File(['c'], 'Фото-палети.jpg', { type: 'image/jpeg' }),
        ]);
        const kind = (name: string) =>
            screen.getByRole('combobox', { name: `Що це за файл: ${name}` });
        expect(kind('Схема-упаковки.xlsx')).toHaveValue('other');
        expect(kind('Накладна-4471-К.pdf')).toHaveValue('invoice');
        expect(kind('Фото-палети.jpg')).toHaveValue('other');

        await user.selectOptions(kind('Фото-палети.jpg'), 'invoice');
        expect(kind('Фото-палети.jpg')).toHaveValue('invoice');
        expect(kind('Накладна-4471-К.pdf')).toHaveValue('invoice');
        expect(storedDraft()?.files).toBe(3);
    });

    it('a press with an unreadable term places nothing and focuses «Термін»', async () => {
        const user = userEvent.setup();
        renderForm({ lastCustomer: 'Замовник А' });
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        await user.type(screen.getByLabelText('Термін'), '31.02');
        await user.click(screen.getByRole('button', { name: /^Розмістити замовлення/ }));

        expect(
            await screen.findByText('Дата — день.місяць.рік, наприклад 12.12.2026'),
        ).toBeInTheDocument();
        await waitFor(() => expect(screen.getByLabelText('Термін')).toHaveFocus());
        expect(ordersApi.place).not.toHaveBeenCalled();
    });
});

/**
 * «Етапи зі сканером» in the form («ЗВ-5», P-183 S6/S7): a new order starts on
 * the four work stages; the ticks ride with the plant's question, so a moved
 * tick redraws the date at once; the press and the correction send them; the
 * server's refusal stands at the block; a correction starts from the order's
 * own ticks, and an order from a server before them reads as the whole line.
 */
describe('OrderForm — the scan stages of the order («ЗВ-5»)', () => {
    const WITHOUT_WELDING = {
        assembly: true,
        welding: false,
        soldering: true,
        testing: true,
        packing: false,
    };
    const tick = (name: string) => screen.getByRole('checkbox', { name });

    beforeEach(() => {
        window.localStorage.clear();
        vi.mocked(ordersApi.articles).mockResolvedValue(ARTICLES);
        vi.mocked(ordersApi.customers).mockResolvedValue(['ТОВ «Дніпро-Енерго»']);
        vi.mocked(ordersApi.place).mockReset();
        vi.mocked(ordersApi.correct).mockReset();
        vi.mocked(ordersApi.get).mockReset();
        vi.mocked(ordersApi.checkStock).mockReset();
        vi.mocked(ordersApi.checkStock).mockResolvedValue(answer());
    });

    it('a new order starts on the four work stages and the check carries them', async () => {
        const user = userEvent.setup();
        renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        expect(tick('Збірка')).toBeChecked();
        expect(tick('ВТК')).toBeChecked();
        expect(tick('Пакування')).not.toBeChecked();
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');

        await waitFor(() => expect(ordersApi.checkStock).toHaveBeenCalled());
        expect(vi.mocked(ordersApi.checkStock).mock.calls[0]?.[1]).toMatchObject({
            route: FULL_LINE,
        });
    });

    it('a moved tick asks the plant at once with the new ticks, and the press places them', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.place).mockResolvedValue(orderDetail({ id: 46 }));
        const { onSaved } = renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        await waitFor(() => expect(ordersApi.checkStock).toHaveBeenCalledTimes(1));

        await user.click(tick('Зварювання'));
        await waitFor(() => expect(ordersApi.checkStock).toHaveBeenCalledTimes(2));
        expect(vi.mocked(ordersApi.checkStock).mock.calls[1]?.[1]).toMatchObject({
            route: WITHOUT_WELDING,
        });
        expect(
            screen.getByText(
                "Без позначки: Зварювання. Сканувати там можна, але це не обов'язково.",
            ),
        ).toBeInTheDocument();

        await user.click(await screen.findByRole('button', { name: /^Розмістити замовлення: / }));
        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(46, []));
        expect(vi.mocked(ordersApi.place).mock.calls[0]?.[0].route).toEqual(WITHOUT_WELDING);
    });

    it('the server refusal of the ticks stands at the block and the page goes there', async () => {
        const user = userEvent.setup();
        const scroll = vi.fn();
        Element.prototype.scrollIntoView = scroll;
        vi.mocked(ordersApi.place).mockRejectedValue(
            new ApiError(422, {
                detail: 'Позначте хоча б один етап зі сканером',
                where: { field: 'route' },
            }),
        );
        renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await addLine(user, 'eve50pl', 'PRO-3S4P-21700-EVE50PL-C01', '2700');
        await user.click(await screen.findByRole('button', { name: /^Розмістити замовлення: / }));

        const block = document.getElementById('order-form-route');
        if (!block) throw new Error('the block carries no refusal anchor');
        expect(
            await within(block).findByText('Позначте хоча б один етап зі сканером'),
        ).toBeInTheDocument();
        await waitFor(() => expect(scroll).toHaveBeenCalledWith({ block: 'center' }));
    });

    it('«Виправити» starts from the order own ticks and sends the moved ones', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.get).mockResolvedValue(
            orderDetail({
                id: 12,
                route: {
                    assembly: true,
                    welding: false,
                    soldering: false,
                    testing: true,
                    packing: false,
                },
                items: [
                    orderItem({
                        battery_id: 3,
                        article: 'PRO-3S4P-21700-EVE50PL-C01',
                        quantity: 1500,
                    }),
                ],
            }),
        );
        vi.mocked(ordersApi.correct).mockResolvedValue(orderDetail({ id: 12 }));
        const { onSaved } = renderForm({ orderId: 12 });

        await waitFor(() => expect(tick('Зварювання')).not.toBeChecked());
        expect(tick('Збірка')).toBeChecked();
        expect(tick('Паяння')).not.toBeChecked();
        await user.click(tick('Паяння'));
        await user.click(screen.getByRole('button', { name: 'Зберегти зміни' }));

        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(12, []));
        expect(vi.mocked(ordersApi.correct).mock.calls[0]?.[1].route).toEqual({
            assembly: true,
            welding: false,
            soldering: true,
            testing: true,
            packing: false,
        });
    });

    it('«Виправити» of an order from a server before the ticks shows the whole line', async () => {
        vi.mocked(ordersApi.get).mockResolvedValue(orderDetail({ id: 13 }));
        renderForm({ orderId: 13 });
        await waitFor(() => expect(tick('Зварювання')).toBeChecked());
        expect(
            screen.getByText('Виріб готовий до відправки після етапу «ВТК».'),
        ).toBeInTheDocument();
    });

    it('the draft keeps the ticks across a reload', async () => {
        const user = userEvent.setup();
        const first = renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await user.click(await screen.findByRole('checkbox', { name: 'Зварювання' }));
        first.unmount();

        renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        expect(await screen.findByRole('checkbox', { name: 'Зварювання' })).not.toBeChecked();
        expect(tick('Паяння')).toBeChecked();
    });
});

describe('OrderForm — a shipped order goes on («ЗВ-7»)', () => {
    const ARTICLE = 'PRO-3S4P-21700-EVE50PL-C01';
    const shippedOrder = (due_date: string | null) =>
        orderDetail({
            id: 12,
            status: 'shipped',
            due_date,
            shipped_at: '2026-10-05T15:00:00+03:00',
            shipped_by_name: 'Мельник Олег',
            items: [orderItem({ battery_id: 3, article: ARTICLE, quantity: 5, made: 5 })],
            acts: {
                may_edit: false,
                may_cancel: false,
                may_ship: false,
                ship_refusal: null,
                may_continue: true,
            },
        });

    beforeEach(() => {
        window.localStorage.clear();
        vi.mocked(ordersApi.articles).mockResolvedValue(ARTICLES);
        vi.mocked(ordersApi.customers).mockResolvedValue(['ТОВ «Дніпро-Енерго»']);
        vi.mocked(ordersApi.correct).mockReset();
        vi.mocked(ordersApi.get).mockReset();
        vi.mocked(ordersApi.checkStock).mockReset();
        vi.mocked(ordersApi.checkStock).mockResolvedValue(answer());
    });

    it('names itself, says what returns it to work, and presses «Повернути в роботу»', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.get).mockResolvedValue(shippedOrder(null));
        vi.mocked(ordersApi.correct).mockResolvedValue(orderDetail({ id: 12 }));
        const { onSaved } = renderForm({ orderId: 12 });

        expect(
            await screen.findByRole('heading', { name: /^Продовжити замовлення/ }),
        ).toBeInTheDocument();
        expect(
            screen.getByText(
                'Замовлення відвантажено повністю. Збільште кількість або додайте виріб — воно повернеться в роботу під тим самим номером.',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByText(/минув — вкажіть новий/)).not.toBeInTheDocument();

        await user.clear(quantityOf(ARTICLE));
        await user.type(quantityOf(ARTICLE), '8');
        await user.click(screen.getByRole('button', { name: 'Повернути в роботу' }));
        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(12, []));
        expect(vi.mocked(ordersApi.correct).mock.calls[0]?.[1]).toMatchObject({
            items: [{ battery_id: 3, quantity: 8 }],
        });
    });

    it('a term already past opens empty and says so, and a new term silences the note', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.get).mockResolvedValue(shippedOrder('2020-03-15'));
        renderForm({ orderId: 12 });

        expect(
            await screen.findByText('Термін 15.03.2020 минув — вкажіть новий або залиште порожнім'),
        ).toBeInTheDocument();
        expect(screen.getByLabelText('Термін')).toHaveValue('');

        await typeTerm(user, '12.12.2099');
        expect(screen.getByLabelText('Термін')).toHaveValue('12.12.2099');
        expect(screen.queryByText(/минув — вкажіть новий/)).not.toBeInTheDocument();
    });

    it('the correction of an order still in work keeps its past term and its own words', async () => {
        vi.mocked(ordersApi.get).mockResolvedValue(
            orderDetail({
                id: 12,
                due_date: '2020-03-15',
                items: [orderItem({ battery_id: 3, article: ARTICLE, quantity: 5 })],
            }),
        );
        renderForm({ orderId: 12 });

        expect(
            await screen.findByRole('heading', { name: /^Виправити замовлення/ }),
        ).toBeInTheDocument();
        expect(screen.getByLabelText('Термін')).toHaveValue('15.03.2020');
        expect(screen.queryByText(/минув — вкажіть новий/)).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти зміни' })).toBeInTheDocument();
    });
});
