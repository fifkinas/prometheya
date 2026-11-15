import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import OrderPage from './OrderPage';
import { ApiError } from '@/api/client';
import { ordersApi, type OrderDetail } from '@/api/orders.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { orderDetail, orderItem, stockAnswer, stockLine } from '@/test/orders';

/**
 * One order («У-2»).
 *
 * What is pinned: the buttons are the server's `acts` and nothing else — a
 * greyed «Відвантажено» says why beside it; both irreversible acts ask first,
 * the cancel with its reason typed in place; the spoiled stages appear only
 * when a pack is spoiled; a closed order says who closed it and when; and the
 * files left behind by a placement are named until they are re-attached.
 */

vi.mock('@/api/orders.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/orders.api')>();
    return {
        ...actual,
        ordersApi: {
            list: vi.fn(),
            get: vi.fn(),
            articles: vi.fn(),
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

function renderPage(detail: OrderDetail, notes: string[] = []) {
    vi.mocked(ordersApi.get).mockResolvedValue(detail);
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
    const onEdit = vi.fn();
    const onBack = vi.fn();
    render(<OrderPage id={detail.id} notes={notes} onBack={onBack} onEdit={onEdit} />, {
        wrapper,
    });
    return { onEdit, onBack };
}

const SHIP_REFUSAL =
    'PRO-3S4P-21700-EVE50E: готово 312 з 1500 — відвантажити можна після ВТК решти';

describe('OrderPage', () => {
    beforeEach(() => {
        vi.mocked(ordersApi.ship).mockReset();
        vi.mocked(ordersApi.cancel).mockReset();
        vi.mocked(ordersApi.removeFile).mockReset();
        vi.mocked(ordersApi.attach).mockReset();
        vi.mocked(ordersApi.setShortage).mockReset();
    });

    it("draws the placer's acts and no shipping", async () => {
        const user = userEvent.setup();
        const { onEdit } = renderPage(orderDetail());
        await user.click(await screen.findByRole('button', { name: 'Виправити' }));
        expect(onEdit).toHaveBeenCalled();
        expect(screen.getByRole('button', { name: 'Скасувати замовлення' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Відвантажено' })).not.toBeInTheDocument();
    });

    it('«Хто робив»: the plant reads the people of this order, the partner gets nothing', async () => {
        renderPage(
            orderDetail({
                people: [
                    {
                        worker_id: 7,
                        full_name: 'Коваль Іван',
                        post_label: 'Зварник',
                        stages: [
                            {
                                stage: 'welded',
                                packs: 120,
                                days: 2,
                                packs_a_day: 60,
                                tempo: { median_seconds: 252, n: 118 },
                                norm_days: null,
                            },
                            {
                                stage: 'soldered',
                                packs: 30,
                                days: 1,
                                packs_a_day: 30,
                                tempo: null,
                                norm_days: null,
                            },
                        ],
                    },
                ],
            }),
        );
        expect(await screen.findByRole('heading', { name: 'Хто робив' })).toBeInTheDocument();
        const row = screen.getByText('Коваль Іван').closest('tr');
        expect(row).toHaveTextContent('Зварювання');
        expect(row).toHaveTextContent('4,2');
        // An order's read carries no norm: a norm is a day's whole work.
        expect(screen.queryByText('Норм-днів')).not.toBeInTheDocument();
    });

    it('draws no «Хто робив» for a viewer the server gave none', async () => {
        renderPage(orderDetail({ people: null }));
        await screen.findByRole('button', { name: 'Виправити' });
        expect(screen.queryByText('Хто робив')).not.toBeInTheDocument();
    });

    it('greys «Відвантажено» with the reason beside it', async () => {
        renderPage(
            orderDetail({
                acts: {
                    may_edit: true,
                    may_cancel: true,
                    may_ship: false,
                    ship_refusal: SHIP_REFUSAL,
                },
            }),
        );
        expect(await screen.findByRole('button', { name: 'Відвантажено' })).toBeDisabled();
        expect(screen.getByText(SHIP_REFUSAL)).toBeInTheDocument();
    });

    it('ships after the confirm, and only then', async () => {
        const user = userEvent.setup();
        const shipped = orderDetail({
            status: 'shipped',
            shipped_at: '2026-10-02T15:00:00+03:00',
            shipped_by_name: 'Директор Заводу',
            acts: { may_edit: false, may_cancel: false, may_ship: false, ship_refusal: null },
        });
        // The server's state after the act: the refetch that follows reads it too.
        vi.mocked(ordersApi.ship).mockImplementation(() => {
            vi.mocked(ordersApi.get).mockResolvedValue(shipped);
            return Promise.resolve(shipped);
        });
        renderPage(
            orderDetail({
                acts: { may_edit: true, may_cancel: true, may_ship: true, ship_refusal: null },
            }),
        );
        await user.click(await screen.findByRole('button', { name: 'Відвантажено' }));
        const dialog = await screen.findByRole('dialog');
        expect(ordersApi.ship).not.toHaveBeenCalled();
        await user.click(within(dialog).getByRole('button', { name: 'Відвантажено' }));

        await waitFor(() => expect(ordersApi.ship).toHaveBeenCalledWith(12));
        expect(await screen.findByText(/Відвантажено .* · Директор Заводу/)).toBeInTheDocument();
    });

    it('cancels with the reason typed in place, behind a confirm', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.cancel).mockRejectedValue(
            new ApiError(409, {
                detail: 'За замовленням уже виготовлено 3 шт — скасувати його тепер можуть лише керівник зміни, директор і програміст',
            }),
        );
        renderPage(orderDetail());
        await user.click(await screen.findByRole('button', { name: 'Скасувати замовлення' }));
        await user.type(screen.getByLabelText('Причина скасування'), 'Клієнт відмовився');
        await user.click(screen.getByRole('button', { name: 'Скасувати замовлення' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Скасувати замовлення' }));

        await waitFor(() => expect(ordersApi.cancel).toHaveBeenCalledWith(12, 'Клієнт відмовився'));
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'За замовленням уже виготовлено 3 шт — скасувати його тепер можуть лише керівник зміни, директор і програміст',
        );
    });

    it('says who cancelled and why, with no acts left', async () => {
        renderPage(
            orderDetail({
                status: 'cancelled',
                cancelled_at: '2026-10-02T10:00:00+03:00',
                cancelled_by_name: 'Мельник Олег',
                cancel_reason: 'Клієнт відмовився',
                acts: { may_edit: false, may_cancel: false, may_ship: false, ship_refusal: null },
            }),
        );
        expect(
            await screen.findByText(/Скасовано .* · Мельник Олег: Клієнт відмовився/),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Виправити' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Прикріпити файл' })).not.toBeInTheDocument();
    });

    it('«ЗВ-0a»: names the stage readiness is counted by when not all four are scanned', async () => {
        renderPage(
            orderDetail({
                percent: 50,
                route_full: false,
                ready_stage: 'assembled',
                ready_stage_word: 'Збірка',
            }),
        );
        expect(
            await screen.findByText('Готовність рахується за етапом «Збірка».'),
        ).toBeInTheDocument();
        // The quarter-a-stage sentence is not true of this route.
        expect(screen.queryByText(/Кожен етап — чверть пакета/)).not.toBeInTheDocument();
    });

    it('«ЗВ-2a»: a short route names every stage it scans, and the thin bar sits on each article', async () => {
        const bar = {
            quantity: 20,
            done: 2,
            waiting: [{ stage: 'assembled', next: 'ready', packs: 8 }],
            idle: 10,
            passed: { assembled: 10, ready: 2 },
        };
        renderPage(
            orderDetail({
                percent: 30,
                total: 20,
                ready: 2,
                route_full: false,
                ready_stage: 'ready',
                ready_stage_word: 'ВТК',
                route_stages: ['assembled', 'ready'],
                route_words: 'Збірка · ВТК',
                unscanned_words: 'Зварювання · Паяння',
                bar,
                stage_percent: { assembled: 50, ready: 10 },
                items: [
                    orderItem({
                        quantity: 20,
                        ready: 2,
                        percent: 30,
                        bar,
                        stage_percent: { assembled: 50, ready: 10 },
                    }),
                ],
            }),
        );
        expect(
            await screen.findByText(
                'Скануємо: Збірка · ВТК. Готовність рахується за етапом «ВТК».',
            ),
        ).toBeInTheDocument();
        expect(screen.getByText('не скануємо: Зварювання · Паяння')).toBeInTheDocument();
        expect(screen.getByRole('columnheader', { name: 'Виконано' })).toBeInTheDocument();
        // The page's bar and the article's thin one.
        expect(screen.getAllByRole('progressbar')).toHaveLength(2);
    });

    it('«ЗВ-0a»: the full route keeps the old page, with no stage line', async () => {
        renderPage(orderDetail({ percent: 0 }));
        expect(await screen.findByText(/Кожен етап — чверть пакета/)).toBeInTheDocument();
        expect(screen.queryByText(/Готовність рахується за етапом/)).not.toBeInTheDocument();
    });

    it('«ЗВ-0a»: a shipped order says the stage it went out at, unless it is «ВТК»', async () => {
        const shipped = {
            status: 'shipped' as const,
            shipped_at: '2026-10-05T15:00:00+03:00',
            shipped_by_name: 'Мельник Олег',
            acts: { may_edit: false, may_cancel: false, may_ship: false, ship_refusal: null },
        };
        renderPage(
            orderDetail({
                ...shipped,
                route_full: false,
                ready_stage: 'assembled',
                ready_stage_word: 'Збірка',
                shipped_stage: 'assembled',
            }),
        );
        expect(await screen.findByText(/Відвантажено за етапом «Збірка»\./)).toBeInTheDocument();
        expect(screen.queryByText(/Готовність рахується за етапом/)).not.toBeInTheDocument();
        cleanup();

        renderPage(orderDetail({ ...shipped, shipped_stage: 'ready' }));
        expect(await screen.findByText(/Відвантажено .* · Мельник Олег/)).toBeInTheDocument();
        expect(screen.queryByText(/Відвантажено за етапом/)).not.toBeInTheDocument();
    });

    it('adds the spoiled columns only when a pack is spoiled', async () => {
        renderPage(
            orderDetail({
                items: [orderItem({ counts: { printed: 10, assembled: 4, defect: 2 } })],
            }),
        );
        expect(await screen.findByRole('columnheader', { name: 'Брак' })).toBeInTheDocument();
        expect(screen.queryByRole('columnheader', { name: 'Списано' })).not.toBeInTheDocument();
        expect(screen.getByRole('columnheader', { name: 'Зібрано' })).toBeInTheDocument();
    });

    it('names the files a placement left behind', async () => {
        renderPage(orderDetail(), ['накладна.pdf: Файл до 5 МБ']);
        expect(await screen.findByText('накладна.pdf: Файл до 5 МБ')).toBeInTheDocument();
    });

    it('deletes a file after the confirm and lists the revisions in words', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.removeFile).mockResolvedValue(undefined);
        renderPage(
            orderDetail({
                files: [
                    {
                        id: 5,
                        kind: 'invoice',
                        filename: 'накладна.pdf',
                        content_type: 'application/pdf',
                        size_bytes: 340 * 1024,
                        uploaded_by_name: 'Мельник Олег',
                        uploaded_at: '2026-10-01T09:16:00+03:00',
                    },
                ],
                revisions: [
                    {
                        revision: 1,
                        changed_by_name: 'Мельник Олег',
                        changed_at: '2026-10-02T11:30:00+03:00',
                        lines: ['PRO-3S4P-21700-EVE50E: 1000 → 1500 шт'],
                        note: 'Днiпро додав партію',
                    },
                ],
            }),
        );
        expect(
            await screen.findByText('PRO-3S4P-21700-EVE50E: 1000 → 1500 шт'),
        ).toBeInTheDocument();
        expect(screen.getByText('Пояснення: Днiпро додав партію')).toBeInTheDocument();
        expect(screen.getByText('Накладна', { selector: 'span' })).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Видалити накладна.pdf' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Видалити файл' }));
        await waitFor(() => expect(ordersApi.removeFile).toHaveBeenCalledWith(12, 5));
    });

    it('«Склад»: the short lines, «Довеземо до» written inline, the arrivals listed', async () => {
        const user = userEvent.setup();
        const short = orderDetail({
            stock_status: 'short',
            stock: stockAnswer({
                status: 'short',
                lines: [stockLine({ in_stock: 2500, short: 500, written_off: 120 })],
                short_words: 'Балансувальний провід 500 шт',
                sentence: 'Не вистачає: Балансувальний провід 500 шт',
            }),
            arrivals: [
                {
                    id: 81,
                    material: 'Балансувальний провід',
                    unit: 'шт',
                    amount: 1000,
                    comment: 'Нова пошта, ТТН 2045',
                    at: '2026-10-02T11:20:00+03:00',
                },
            ],
        });
        vi.mocked(ordersApi.setShortage).mockImplementation((_id, body) => {
            const saved = orderDetail({
                ...short,
                shortage_note: body.note,
                shortage_eta: body.eta,
            });
            vi.mocked(ordersApi.get).mockResolvedValue(saved);
            return Promise.resolve(saved);
        });
        renderPage(short);

        expect(
            await screen.findByText('Не вистачає: Балансувальний провід 500 шт'),
        ).toBeInTheDocument();
        // The order's own write-offs get their column only when there are some.
        expect(
            screen.getByRole('columnheader', { name: 'Списано за сканами' }),
        ).toBeInTheDocument();
        const arrivals = screen.getByRole('region', { name: 'Надійшло для цього замовлення' });
        expect(within(arrivals).getByText('Нова пошта, ТТН 2045')).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Вказати, коли довеземо' }));
        await user.type(screen.getByLabelText('Довеземо до'), '2026-10-15');
        await user.type(screen.getByLabelText('Що і як довеземо'), 'стрічку везе пошта');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(ordersApi.setShortage).toHaveBeenCalledWith(12, {
                note: 'стрічку везе пошта',
                eta: '2026-10-15',
            }),
        );
        expect(
            await screen.findByText('Довеземо до 15.10.2026: стрічку везе пошта'),
        ).toBeInTheDocument();
    });

    it('a green order without a word offers no «Довеземо до»', async () => {
        renderPage(orderDetail());
        expect(await screen.findByText('Складу вистачає')).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Вказати, коли довеземо' }),
        ).not.toBeInTheDocument();
    });

    it("the server's refusal of a past date stands under the field", async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.setShortage).mockRejectedValue(
            new ApiError(422, { detail: 'Дата довезення не може бути в минулому' }),
        );
        renderPage(
            orderDetail({
                stock_status: 'short',
                stock: stockAnswer({
                    status: 'short',
                    lines: [stockLine({ short: 10 })],
                    sentence: 'Не вистачає: Балансувальний провід 10 шт',
                }),
            }),
        );
        await user.click(await screen.findByRole('button', { name: 'Вказати, коли довеземо' }));
        await user.type(screen.getByLabelText('Довеземо до'), '2026-09-01');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Дата довезення не може бути в минулому',
        );
    });
});
