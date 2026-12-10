import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import OrdersTab from './OrdersTab';
import { ApiError } from '@/api/client';
import { ordersApi } from '@/api/orders.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';
import { useStationChannel } from '@/hooks/useStationChannel';
import { order, orderDetail, orderItem, stockAnswer, stockLine } from '@/test/orders';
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
        expect(screen.getByText(/термін 15\.01\.2020 — минув/)).toHaveClass('text-danger');
        expect(screen.getByText('≈ 08.10')).toBeInTheDocument();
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
        // The article line under it, and the way to the order page.
        expect(screen.getByText('PRO-3S4P-21700-EVE50E')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Відкрити замовлення' }));
        expect(ordersApi.get).toHaveBeenCalledWith(12);
    });

    it('«ЗВ-1»: a shipped order says what went out and what is left', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.list).mockImplementation((status) =>
            Promise.resolve(
                status === 'shipped'
                    ? [
                          order({ id: 12, status: 'shipped', shipped: 300, remaining: 1200 }),
                          order({ id: 13, status: 'shipped', order_number: 'ORD-00013' }),
                      ]
                    : [],
            ),
        );
        renderTab();
        await screen.findByText(/Замовлень у роботі немає/);
        await user.click(screen.getByRole('button', { name: 'Відвантажено' }));

        expect(await screen.findByText('Відправлено 300 · Залишилось 1 200')).toBeInTheDocument();
        // Nothing sent yet, or an older server: no line at all.
        expect(screen.getAllByText(/^Відправлено /)).toHaveLength(1);
    });

    it('«ЗВ-3»: a shipped order says how many were packed once one was', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.list).mockImplementation((status) =>
            Promise.resolve(
                status === 'shipped'
                    ? [
                          order({ id: 12, status: 'shipped', packed: 40 }),
                          order({ id: 13, status: 'shipped', order_number: 'ORD-00013' }),
                      ]
                    : [],
            ),
        );
        renderTab();
        await screen.findByText(/Замовлень у роботі немає/);
        await user.click(screen.getByRole('button', { name: 'Відвантажено' }));

        expect(await screen.findByText(/^Упаковано 40 з /)).toBeInTheDocument();
        expect(screen.getAllByText(/^Упаковано /)).toHaveLength(1);
    });

    it('shows the last correction in words under a shipped row', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.list).mockImplementation((status) =>
            Promise.resolve(
                status === 'shipped'
                    ? [
                          order({
                              status: 'shipped',
                              last_revision: {
                                  revision: 2,
                                  changed_by_name: 'Мельник Олег',
                                  changed_at: '2026-10-02T11:30:00+03:00',
                                  lines: ['PRO-3S4P-21700-EVE50E: 1000 → 1500 шт'],
                                  note: null,
                              },
                          }),
                      ]
                    : [],
            ),
        );
        renderTab();
        await screen.findByText(/Замовлень у роботі немає/);
        await user.click(screen.getByRole('button', { name: 'Відвантажено' }));

        expect(
            await screen.findByText(
                /Зміна 2 · Мельник Олег · .*: PRO-3S4P-21700-EVE50E: 1000 → 1500 шт/,
            ),
        ).toBeInTheDocument();
    });

    it('switches status by the chips and opens an order on a tap', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.list).mockImplementation((status) =>
            Promise.resolve(status === 'shipped' ? [order({ id: 31, status: 'shipped' })] : []),
        );
        vi.mocked(ordersApi.get).mockResolvedValue(
            orderDetail({ id: 31, status: 'shipped', acts: noActs() }),
        );
        renderTab();

        await screen.findByText(/Замовлень у роботі немає/);
        await user.click(screen.getByRole('button', { name: 'Відвантажено' }));
        expect(screen.getByRole('button', { name: 'Відвантажено' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        await user.click(await screen.findByRole('button', { name: /№\s31/ }));

        // «№ 31» is an `OrderNo` inside the title: the sign in the sans face, the digits in mono.
        expect(await screen.findByText(sentence('Замовлення № 31'))).toBeInTheDocument();
        expect(ordersApi.get).toHaveBeenCalledWith(31);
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
        await user.click(screen.getByRole('button', { name: 'Відвантажено' }));
        await user.click(screen.getByRole('button', { name: 'Завантажити xlsx' }));
        expect(ordersApi.exportList).toHaveBeenCalledWith('shipped');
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

function noActs() {
    return { may_edit: false, may_cancel: false, may_ship: false, ship_refusal: null };
}
