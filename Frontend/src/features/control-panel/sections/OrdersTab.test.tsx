import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import OrdersTab from './OrdersTab';
import { ApiError } from '@/api/client';
import { orderDraftsApi } from '@/api/orderDrafts.api';
import { orderInsightApi } from '@/api/orderInsight.api';
import { ordersApi } from '@/api/orders.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';
import { useStationChannel } from '@/hooks/useStationChannel';
import { order, orderDetail, orderItem, stockAnswer, stockLine } from '@/test/orders';
import { trend, trendCounts } from '@/test/orderTrend';
import { sentence } from '@/test/text';

/**
 * «Замовлення» («У-2»): the list both sides read.
 *
 * What is pinned: each status says what its emptiness means; a row carries the
 * whole order in one read (what, when, how far) with a gone-by due date marked;
 * a corrected order shows its last change in words under the row — the durable
 * trace, not a toast; and the plant's socket is asked for only when the viewer
 * holds it, the partner's tab living on its poll.
 */

vi.mock('@/api/orders.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/orders.api')>();
    return {
        ...actual,
        ordersApi: {
            list: vi.fn(),
            closedPage: vi.fn(),
            counts: vi.fn(),
            close: vi.fn(),
            archive: vi.fn(),
            unarchive: vi.fn(),
            get: vi.fn(),
            units: vi.fn(),
            articles: vi.fn(),
            place: vi.fn(),
            correct: vi.fn(),
            cancel: vi.fn(),
            ship: vi.fn(),
            attach: vi.fn(),
            download: vi.fn(),
            removeFile: vi.fn(),
            exportList: vi.fn(),
        },
    };
});

vi.mock('@/api/orderDrafts.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/orderDrafts.api')>();
    return {
        ...actual,
        orderDraftsApi: { list: vi.fn(), get: vi.fn(), save: vi.fn(), remove: vi.fn() },
    };
});
vi.mock('@/api/orderInsight.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/orderInsight.api')>();
    return { ...actual, orderInsightApi: { trend: vi.fn(), battery: vi.fn() } };
});
vi.mock('@/hooks/useDashboardChannel', () => ({ useDashboardChannel: vi.fn(() => false) }));
vi.mock('@/hooks/useStationChannel', () => ({ useStationChannel: vi.fn(() => false) }));

function renderTab(live = true) {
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
    return { ...render(<OrdersTab live={live} />, { wrapper }), queryClient };
}

describe('OrdersTab', () => {
    beforeEach(() => {
        vi.mocked(ordersApi.list).mockReset();
        vi.mocked(ordersApi.get).mockReset();
        vi.mocked(ordersApi.articles).mockResolvedValue([]);
        vi.mocked(ordersApi.closedPage).mockReset().mockResolvedValue([]);
        vi.mocked(ordersApi.archive).mockReset();
        vi.mocked(orderInsightApi.trend).mockReset().mockResolvedValue(trend());
        vi.mocked(ordersApi.counts).mockResolvedValue({
            placed: 5,
            shipped: 2,
            cancelled: 0,
            archived: 1,
            drafts: 2,
        });
        vi.mocked(useDashboardChannel).mockClear();
        vi.mocked(useStationChannel).mockClear();
    });

    it('says what an empty status means instead of drawing nothing', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([]);
        renderTab();
        expect(
            await screen.findByText('Замовлень у роботі немає. «Нове замовлення» відкриває форму.'),
        ).toBeInTheDocument();
        expect(ordersApi.list).toHaveBeenCalledWith('placed');
    });

    it('keeps the rows a failed poll could not replace, and says so', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([order()]);
        const { queryClient } = renderTab();
        expect(await screen.findByText(sentence('№ 12'))).toBeInTheDocument();

        vi.mocked(ordersApi.list).mockRejectedValue(new ApiError(502, null));
        await queryClient.refetchQueries();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Список замовлень не оновився, показано останній',
        );
        expect(screen.getByText(sentence('№ 12'))).toBeInTheDocument();

        vi.mocked(ordersApi.list).mockResolvedValue([order()]);
        await userEvent.click(screen.getByRole('button', { name: 'Завантажити ще раз' }));
        await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
        expect(screen.getByText(sentence('№ 12'))).toBeInTheDocument();
    });

    it('says a first read that failed, with the way to try again', async () => {
        vi.mocked(ordersApi.list).mockRejectedValue(new ApiError(502, null));
        renderTab();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Список замовлень не завантажився',
        );
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });

    it('«ЗВ-2»: an order in work is a board row — name, customer, due date, date, stock', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([
            order({
                due_date: '2020-01-15',
                external_number: 'DN-881',
                items: [orderItem(), orderItem({ battery_id: 8, article: '8S4P', quantity: 200 })],
                total: 1700,
                eta: {
                    state: 'estimate',
                    days: 3.5,
                    hours: 28,
                    at: '2026-10-08',
                    bottleneck: 'soldered',
                    stages: [],
                    articles: [],
                    ahead: [],
                },
            }),
        ]);
        renderTab();

        const row = await screen.findByRole('button', { name: /DN-881/ });
        expect(row).toHaveAttribute('aria-expanded', 'false');
        expect(screen.getByText(sentence('№ 12'))).toBeInTheDocument();
        expect(screen.getByText('15.01.2020')).toBeInTheDocument();
        expect(screen.getByText(/^прострочено на \d+ д/)).toHaveClass('text-danger');
        // The term is gone, so the estimate gives way; the count says it too.
        expect(screen.queryByText(/≈ 08\.10/)).toBeNull();
        expect(screen.getByText('прострочено')).toHaveClass('text-danger');
        expect(screen.getByText('складу вистачає')).toBeInTheDocument();
        // «Замовлено» and «Залишилось» of the row are the two articles together,
        // and «Всього» repeats the one row.
        const table = screen.getByRole('table');
        expect(within(table).getAllByText('1 700')).toHaveLength(4);
    });

    it('«ЗВ-2»: the board draws «№» as a sign beside mono digits, as the list did (P-167)', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([
            order({ id: 12, external_number: 'DN-881' }),
            order({ id: 14, external_number: null }),
        ]);
        renderTab();
        await screen.findByRole('button', { name: /DN-881/ });

        for (const id of [12, 14]) {
            const digits = screen.getByText(String(id), { selector: 'span' });
            expect(digits).toHaveClass('font-mono');
            const sign = digits.parentElement?.firstElementChild;
            expect(sign).toHaveTextContent('№');
            expect(sign).toHaveClass('font-sans');
            expect(digits.parentElement?.textContent).toBe(`№\u00a0${String(id)}`);
        }
    });

    it('«ЗВ-2»: an opened row names the date in a sentence and what the order is short of', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.list).mockResolvedValue([
            order({
                due_date: '2099-12-31',
                stock_status: 'short',
                shortage_eta: '2026-10-15',
                stock: stockAnswer({
                    status: 'short',
                    lines: [stockLine({ short: 500 })],
                    short_words: 'Балансувальний провід 500 шт',
                    sentence: 'Не вистачає: Балансувальний провід 500 шт',
                }),
                eta: { state: 'unknown', unknown_stage: 'welded', articles: [], ahead: [] },
            }),
        ]);
        renderTab();

        const row = await screen.findByRole('button', { name: /№\s12/ });
        expect(screen.getByText('не вистачає')).toHaveClass('text-danger');
        expect(screen.getByText('дата невідома')).toHaveClass('text-warning');

        await user.click(row);
        expect(screen.getByText(/не вистачає: Балансувальний провід 500 шт/)).toHaveClass(
            'text-danger',
        );
        expect(screen.getByText(/довеземо до 15\.10\.2026/)).toBeInTheDocument();
        expect(
            screen.getByText('Термін ще не порахувати: темп зварювання ще не виміряно'),
        ).toHaveClass('text-warning');
        // The article stands on the row and on its line; and the way to the order page.
        expect(screen.getAllByText('PRO-3S4P-21700-EVE50E')).toHaveLength(2);
        await user.click(screen.getByRole('button', { name: 'Відкрити замовлення' }));
        expect(ordersApi.get).toHaveBeenCalledWith(12);
    });

    it('«ЗВ-13»: a row says today against the last worked day, and the sentence when opened', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.list).mockResolvedValue([
            order({ items: [orderItem({ item_id: 4 })] }),
            order({ id: 13, items: [orderItem({ item_id: 5, battery_id: 8, article: '8S4P' })] }),
        ]);
        const line = trendCounts({
            now: 320,
            last_worked: { date: '2026-12-12', count: 286, whole: 400 },
        });
        vi.mocked(orderInsightApi.trend).mockResolvedValue(
            trend({
                orders: [
                    {
                        order_id: 12,
                        ...line,
                        items: [{ item_id: 4, battery_id: 7, article: 'A', ...line }],
                    },
                    {
                        order_id: 13,
                        ...trendCounts({ now: 0, last_worked: null }),
                        items: [],
                    },
                ],
            }),
        );
        renderTab();
        const row = (await screen.findByText('▲ 12 % до суботи')).closest('tr')!;
        expect(row).toHaveTextContent('+320');
        // The cell names the weekday; the date stands in its sentence and over the table.
        expect(row).toHaveTextContent('Зроблено 320, на 12 % більше, ніж у суботу, 12.12');
        expect(screen.getByText(sentence('№ 13')).closest('tr')).toHaveTextContent('ще не робили');
        // The rows' own sum under the column, and the plant's number over the table.
        expect(within(screen.getByRole('table')).getAllByText('+320')).toHaveLength(2);
        expect(screen.getByText('+775')).toBeVisible();

        await user.click(within(row).getByRole('button', { name: /№\s12/ }));
        expect(
            screen.getByText('Сьогодні до 14:05 зроблено 320. У суботу, 12.12, до 14:05 було 286.'),
        ).toBeVisible();
        // By article the same number stands on the article's row.
        await user.click(screen.getByRole('button', { name: 'за артикулом' }));
        expect(screen.getByText('▲ 12 % до суботи').closest('tr')).toHaveTextContent(
            'PRO-3S4P-21700-EVE50E',
        );
    });

    it('«ЗВ-13»: a comparison that did not load leaves the board standing, and says so', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([order()]);
        vi.mocked(orderInsightApi.trend).mockRejectedValue(new ApiError(502, null));
        renderTab();
        expect(await screen.findByText(/Порівняння за сьогодні не завантажилось/)).toBeVisible();
        expect(screen.getByRole('button', { name: /№\s12/ })).toBeVisible();
    });

    const SHIPPED = order({
        id: 4,
        status: 'shipped',
        total: 2010,
        items: [orderItem({ quantity: 2010, shipped: 1920 })],
        closed_short: true,
        close_reason: 'решту не чекає',
        unsent: [{ item_id: 4, article: 'PRO-3S4P-21700-EVE50E', quantity: 90 }],
        shipped_at: '2026-12-14T12:20:00+00:00',
        shipped_by_name: 'Мельник Олег',
    });
    const status = (name: RegExp) =>
        within(screen.getByRole('group', { name: 'Список замовлень' })).getByRole('button', {
            name,
        });

    it('«ЗВ-9»: the switch counts every list, and a closed one says how it ended', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([order()]);
        vi.mocked(ordersApi.closedPage).mockResolvedValue([SHIPPED]);
        vi.mocked(ordersApi.get).mockResolvedValue(orderDetail({ id: 4, status: 'shipped' }));
        renderTab();
        expect(await screen.findByRole('button', { name: 'Відвантажено 2' })).toBeVisible();
        await userEvent.click(status(/Відвантажено/));

        const row = (await screen.findAllByRole('row'))[1]!;
        expect(row).toHaveTextContent('1 920 з 2 010');
        expect(row).toHaveTextContent('закрито вручну: решту не чекає · не відвантажено 90');
        expect(row).toHaveTextContent('14.12.2026 о 14:20, Мельник Олег');
        // Opened on the last month, and the words go as they are typed.
        await userEvent.type(screen.getByRole('searchbox'), 'ВІМСАП');
        await waitFor(() =>
            expect(ordersApi.closedPage).toHaveBeenLastCalledWith(
                'shipped',
                expect.objectContaining({ q: 'ВІМСАП', date_from: expect.any(String), offset: 0 }),
            ),
        );
        await userEvent.click(within(row).getByRole('button', { name: /^№\s4$/ }));
        expect(ordersApi.get).toHaveBeenCalledWith(4);
    });

    it('«ЗВ-9»: «В архів» is the server’s to refuse, and its words are shown', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([]);
        vi.mocked(ordersApi.closedPage).mockResolvedValue([SHIPPED]);
        vi.mocked(ordersApi.archive).mockRejectedValueOnce(
            new ApiError(409, { detail: 'Замовлення вже в архіві: Мельник Олег' }),
        );
        renderTab();
        await userEvent.click(status(/Відвантажено/));
        const act = await screen.findByRole('button', { name: 'В архів: № 4' });
        await userEvent.click(act);
        expect(await screen.findByText('Замовлення вже в архіві: Мельник Олег')).toBeVisible();

        vi.mocked(ordersApi.archive).mockResolvedValueOnce(
            orderDetail({ id: 4, status: 'shipped' }),
        );
        await userEvent.click(act);
        expect(await screen.findByText('№ 4 перенесено в архів')).toBeVisible();
    });

    it('«ЗВ-8»: the drafts are listed, opened, and deleted after one question', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([]);
        vi.mocked(orderDraftsApi.list).mockResolvedValue([
            {
                token: 'kept',
                updated_at: '2026-12-14T11:40:00+00:00',
                customer: 'ВІМСАП',
                items: 'PRO-8S4P-21700-EVE50E-01 × 1 500, PRO-6S3P-21700-50S-01 × 800',
                total: 2300,
                due: '2027-01-31',
            },
        ]);
        vi.mocked(orderDraftsApi.remove).mockResolvedValue(undefined);
        renderTab();
        await userEvent.click(status(/Чернетки/));
        const row = (await screen.findAllByRole('row'))[1]!;
        expect(row).toHaveTextContent('термін 31.01.2027');
        expect(within(row).getByText('PRO-6S3P-21700-50S-01')).toBeVisible();
        expect(row).toHaveTextContent('2 300 шт');
        expect(row).toHaveTextContent('змінено 14.12 о 13:40');
        // A draft is not a list of orders: there is no workbook of it.
        expect(screen.queryByRole('button', { name: 'Завантажити xlsx' })).toBeNull();

        await userEvent.click(within(row).getByRole('button', { name: 'Видалити: ВІМСАП' }));
        const asked = await screen.findByRole('dialog');
        expect(asked).toHaveTextContent('ВІМСАП: PRO-8S4P-21700-EVE50E-01 × 1 500');
        vi.mocked(orderDraftsApi.list).mockResolvedValue([]);
        await userEvent.click(within(asked).getByRole('button', { name: 'Видалити чернетку' }));
        expect(await screen.findByText('Чернетку видалено')).toBeVisible();
        expect(orderDraftsApi.remove).toHaveBeenCalledWith('kept');
        expect(
            await screen.findByText(
                'Чернеток немає. Незавершене нове замовлення зберігається тут саме.',
            ),
        ).toBeVisible();
    });

    it('the partner, with no socket, still polls the board every 30 s', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        try {
            vi.mocked(ordersApi.list).mockResolvedValue([order()]);
            renderTab(false);
            await screen.findByRole('button', { name: /№\s12/ });
            expect(ordersApi.list).toHaveBeenCalledTimes(1);

            await vi.advanceTimersByTimeAsync(30_000);
            await waitFor(() => expect(ordersApi.list).toHaveBeenCalledTimes(2));
            expect(useStationChannel).toHaveBeenLastCalledWith(
                'production',
                [
                    ['orders', 'list', 'placed'],
                    ['orders', 'units'],
                    ['orders', 'trend'],
                    ['orders', 'battery'],
                ],
                false,
                undefined,
                { minIntervalMs: 5000 },
            );
        } finally {
            vi.useRealTimers();
        }
    });

    it('the plant refetches the board on scans, throttled', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([order()]);
        renderTab(true);
        await screen.findByRole('button', { name: /№\s12/ });
        expect(useStationChannel).toHaveBeenLastCalledWith(
            'production',
            expect.any(Array),
            true,
            undefined,
            { minIntervalMs: 5000 },
        );
    });

    it('downloads the list of the chosen status as a workbook', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.list).mockResolvedValue([]);
        vi.mocked(ordersApi.exportList).mockResolvedValue(undefined);
        renderTab();
        await screen.findByText(/Замовлень у роботі немає/);
        await user.click(screen.getByRole('button', { name: 'Завантажити xlsx' }));
        expect(ordersApi.exportList).toHaveBeenLastCalledWith('placed', {});
        await user.click(status(/Відвантажено/));
        await user.click(screen.getByRole('button', { name: 'Завантажити xlsx' }));
        // The workbook is the list on screen: the same search and the same period.
        expect(ordersApi.exportList).toHaveBeenLastCalledWith(
            'shipped',
            expect.objectContaining({ date_from: expect.any(String) }),
        );
    });

    it('asks for the plant socket only for a viewer who holds it', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([]);
        renderTab(false);
        await screen.findByText(/Замовлень у роботі немає/);
        expect(useDashboardChannel).toHaveBeenCalledWith(['orders'], false, 'orders');
    });

    it('opens the form and comes back to the list', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.list).mockResolvedValue([]);
        renderTab();
        await user.click(await screen.findByRole('button', { name: 'Нове замовлення' }));
        expect(
            await screen.findByRole('button', { name: 'Розмістити замовлення' }),
        ).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'До списку' }));
        await waitFor(() =>
            expect(screen.getByRole('button', { name: 'Нове замовлення' })).toBeInTheDocument(),
        );
    });
});
