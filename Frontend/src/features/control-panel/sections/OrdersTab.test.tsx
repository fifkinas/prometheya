import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import OrdersTab from './OrdersTab';
import { ApiError } from '@/api/client';
import { ordersApi } from '@/api/orders.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';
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

    it('reads a whole order in one row, the gone-by due date marked', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([
            order({
                due_date: '2020-01-15',
                external_number: 'DN-881',
                items: [orderItem(), orderItem({ battery_id: 8, article: '8S4P', quantity: 200 })],
                total: 1700,
                ready: 312,
            }),
        ]);
        renderTab();

        expect(await screen.findByText(sentence('№ 12'))).toBeInTheDocument();
        expect(screen.getByText('їхній номер DN-881')).toBeInTheDocument();
        expect(screen.getByText('PRO-3S4P-21700-EVE50E × 1 500, 8S4P × 200')).toBeInTheDocument();
        expect(screen.getByText(/термін 15\.01\.2020 — минув/)).toHaveClass('text-danger');
        expect(screen.getByText(/готово 312 з 1/)).toBeInTheDocument();
    });

    it('«ЗВ-1»: a row says what went out and what is left once a truck has left', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([
            order({ id: 12, ready: 500, shipped: 300, on_shelf: 200, remaining: 1200 }),
            order({ id: 13, order_number: 'ORD-00013', shipped: 0, remaining: 1500 }),
        ]);
        renderTab();

        expect(await screen.findByText('Відправлено 300 · Залишилось 1 200')).toBeInTheDocument();
        // Nothing sent yet, or an older server: no line at all.
        expect(screen.getAllByText(/^Відправлено /)).toHaveLength(1);
    });

    it('«ЗВ-3»: a row says how many are packed once one is, ticked or not', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([
            order({ id: 12, packed: 40 }),
            order({ id: 13, order_number: 'ORD-00013' }),
        ]);
        renderTab();

        expect(await screen.findByText(/^Упаковано 40 з /)).toBeInTheDocument();
        // Nothing packed yet, or an older server: no line at all.
        expect(screen.getAllByText(/^Упаковано /)).toHaveLength(1);
    });

    it('says what the order is short of in danger, with «довеземо до» beside it', async () => {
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
            }),
            order({ id: 13 }),
        ]);
        renderTab();

        expect(await screen.findByText(/не вистачає: Балансувальний провід 500 шт/)).toHaveClass(
            'text-danger',
        );
        expect(screen.getByText(/довеземо до 15\.10\.2026/)).toBeInTheDocument();
        expect(screen.getByText('складу вистачає')).toBeInTheDocument();
    });

    it('shows the last correction in words under the row', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([
            order({
                due_date: '2099-12-31',
                last_revision: {
                    revision: 2,
                    changed_by_name: 'Мельник Олег',
                    changed_at: '2026-10-02T11:30:00+03:00',
                    lines: ['PRO-3S4P-21700-EVE50E: 1000 → 1500 шт', 'термін: — → 31.12.2099'],
                    note: null,
                },
            }),
        ]);
        renderTab();

        expect(
            await screen.findByText(
                /Зміна 2 · Мельник Олег · .*: PRO-3S4P-21700-EVE50E: 1000 → 1500 шт; термін: — → 31\.12\.2099/,
            ),
        ).toBeInTheDocument();
        expect(screen.getByText(/термін 31\.12\.2099/)).not.toHaveClass('text-danger');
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

    it('draws the bar and the date under an order in work («У-3»)', async () => {
        vi.mocked(ordersApi.list).mockResolvedValue([
            order({
                ready: 312,
                percent: 62.5,
                passed: { assembled: 820, welded: 410, soldered: 340, testing: 312 },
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
            order({
                id: 13,
                eta: { state: 'unknown', unknown_stage: 'welded', articles: [], ahead: [12] },
            }),
        ]);
        renderTab();

        const bars = await screen.findAllByRole('progressbar');
        expect(bars[0]).toHaveAttribute('aria-valuenow', '62.5');
        expect(
            screen.getByText('≈ 3 дні 4 год — до 08.10.2026 · вузьке місце — паяння'),
        ).toBeInTheDocument();
        expect(
            screen.getByText('Термін ще не порахувати: темп зварювання ще не виміряно'),
        ).toHaveClass('text-warning');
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
