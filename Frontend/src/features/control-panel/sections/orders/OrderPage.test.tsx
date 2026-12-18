import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import OrderPage from './OrderPage';
import { ApiError } from '@/api/client';
import {
    ordersApi,
    type OrderDetail,
    type OrderFile,
    type OrderShipment,
    type OrderTruck,
} from '@/api/orders.api';
import { foremanKeys } from '@/api/queryKeys';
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
            close: vi.fn(),
            archive: vi.fn(),
            unarchive: vi.fn(),
            ship: vi.fn(),
            sendShipment: vi.fn(),
            voidShipment: vi.fn(),
            setWaybill: vi.fn(),
            attachWaybill: vi.fn(),
            downloadWaybill: vi.fn(),
            voidWaybill: vi.fn(),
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
    // The signed-in card whose draft this browser keeps (a test person).
    queryClient.setQueryData(foremanKeys.session(), { status: 'success', worker_pk: 7 });
    const onEdit = vi.fn();
    const onBack = vi.fn();
    const onRepeat = vi.fn();
    render(
        <OrderPage
            id={detail.id}
            notes={notes}
            onBack={onBack}
            onEdit={onEdit}
            onRepeat={onRepeat}
        />,
        { wrapper },
    );
    return { onEdit, onBack, onRepeat };
}

const SHIP_REFUSAL =
    'PRO-3S4P-21700-EVE50E: готово 312 з 1500 — відвантажити можна після ВТК решти';

describe('OrderPage', () => {
    it('«Повторити замовлення» stands on an order of any status and asks nothing', async () => {
        const user = userEvent.setup();
        const detail = orderDetail({ status: 'shipped' });
        const { onRepeat } = renderPage(detail);
        await user.click(await screen.findByRole('button', { name: 'Повторити замовлення' }));
        expect(onRepeat).toHaveBeenCalledWith(detail);
    });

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
        // «У-3b»: packs an hour of work, the time a pack takes under it.
        expect(screen.getByRole('columnheader', { name: 'За годину роботи' })).toBeInTheDocument();
        expect(screen.queryByText('Темп, хв/шт')).not.toBeInTheDocument();
        const tempo = screen.getByTitle('Медіана 118 проміжків між скануваннями');
        expect(tempo).toHaveTextContent(/^144,2 хв на штуку$/);
        expect(
            screen.getByText(
                'Пакети цього замовлення за скануваннями: хто, на якому етапі, скільки за день і за годину роботи.',
            ),
        ).toBeInTheDocument();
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

    it('«ЗВ-9»: cancels with one of four reasons, and only «Інше» needs words', async () => {
        const user = userEvent.setup();
        const REFUSED = 'За замовленням уже виготовлено 3 шт';
        vi.mocked(ordersApi.cancel).mockRejectedValueOnce(new ApiError(409, { detail: REFUSED }));
        renderPage(orderDetail({ total: 2010, shipped: 1920, remaining: 90 }));
        await user.click(await screen.findByRole('button', { name: 'Скасувати замовлення' }));
        const asked = screen.getByRole('region', { name: 'Скасувати замовлення № 12' });
        expect(asked).toHaveTextContent(/1\s920 шт уже відправлено/);
        expect(asked).toHaveTextContent('решту 90 шт завод не робитиме');
        const press = within(asked).getByRole('button', { name: 'Скасувати замовлення № 12' });

        // Nothing chosen, then «Інше» without its words: each said where it is missing.
        await user.click(press);
        expect(within(asked).getByRole('alert')).toHaveTextContent('Виберіть причину скасування');
        await user.click(within(asked).getByRole('radio', { name: 'Інше' }));
        await user.click(press);
        expect(within(asked).getByText('Напишіть, що сталося')).toBeVisible();
        expect(ordersApi.cancel).not.toHaveBeenCalled();

        await user.type(within(asked).getByLabelText('Що сталося'), 'перенесли на рік');
        await user.click(press);
        await waitFor(() =>
            expect(ordersApi.cancel).toHaveBeenCalledWith(12, 'перенесли на рік', 'other'),
        );
        // Refused: the server's words, and what was typed is still there.
        expect(await within(asked).findByRole('alert')).toHaveTextContent(REFUSED);
        expect(within(asked).getByLabelText('Що сталося')).toHaveValue('перенесли на рік');

        vi.mocked(ordersApi.cancel).mockResolvedValueOnce(
            orderDetail({
                status: 'cancelled',
                cancel_kind: 'mistake',
                cancel_reason: 'Помилка при введенні',
                cancelled_at: '2026-12-14T10:12:00+02:00',
                cancelled_by_name: 'Мельник Олег',
            }),
        );
        await user.clear(within(asked).getByLabelText('Що сталося'));
        await user.click(within(asked).getByRole('radio', { name: 'Помилка при введенні' }));
        await user.click(press);
        await waitFor(() => expect(ordersApi.cancel).toHaveBeenLastCalledWith(12, '', 'mistake'));
        await waitFor(() => expect(asked).not.toBeInTheDocument());
    });

    const acts = (over: Partial<OrderDetail['acts']>): OrderDetail['acts'] => ({
        may_edit: false,
        may_cancel: false,
        may_ship: false,
        ship_refusal: null,
        ...over,
    });

    it('«ЗВ-9»: closes with a reason, and names what does not leave', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.close).mockResolvedValue(
            orderDetail({
                status: 'shipped',
                total: 2010,
                shipped: 1920,
                remaining: 90,
                closed_short: true,
                close_reason: 'решту не чекає',
                unsent: [{ item_id: 1, article: 'PRO-3S4P', quantity: 90 }],
                shipped_at: '2026-12-14T14:20:00+02:00',
                shipped_by_name: 'Мельник Олег',
                acts: acts({ may_archive: true }),
            }),
        );
        renderPage(
            orderDetail({
                total: 2010,
                shipped: 1920,
                remaining: 90,
                acts: acts({ may_close: true, close_refusal: null }),
            }),
        );
        await user.click(await screen.findByRole('button', { name: 'Закрити замовлення' }));
        const press = screen.getByRole('button', { name: 'Закрити, не відвантаживши 90 шт' });
        await user.click(press);
        expect(screen.getByText('Вкажіть причину закриття')).toBeVisible();
        expect(ordersApi.close).not.toHaveBeenCalled();
        vi.mocked(ordersApi.get).mockResolvedValue(
            await vi.mocked(ordersApi.close).getMockImplementation()!(12, ''),
        );
        await user.type(screen.getByLabelText('Причина закриття'), ' решту не чекає ');
        await user.click(press);
        await waitFor(() => expect(ordersApi.close).toHaveBeenCalledWith(12, 'решту не чекає'));
        expect(
            await screen.findByText(/Закрито вручну 14\.12 о 14:20, Мельник Олег:/),
        ).toBeVisible();
        expect(screen.getByText('Не відвантажено 90.')).toBeVisible();
        expect(screen.getByRole('button', { name: 'В архів' })).toBeEnabled();
    });

    it('«ЗВ-9»: a closing the server refuses stands greyed with its reason', async () => {
        const why = 'Нічого не відправлено. Таке замовлення скасовують, а не закривають.';
        renderPage(orderDetail({ acts: acts({ may_close: false, close_refusal: why }) }));
        expect(await screen.findByRole('button', { name: 'Закрити замовлення' })).toBeDisabled();
        expect(screen.getByText(`Закрити не можна. ${why}`)).toBeVisible();
    });

    it('«ЗВ-9»: an archived order comes back from the archive', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.unarchive).mockResolvedValue(orderDetail({ status: 'shipped' }));
        renderPage(
            orderDetail({
                status: 'shipped',
                archived_at: '2026-12-14T14:22:00+02:00',
                archived_by_name: 'Мельник Олег',
                acts: acts({ may_unarchive: true }),
            }),
        );
        expect(await screen.findByText('в архіві з 14.12.2026, Мельник Олег')).toBeVisible();
        await user.click(screen.getByRole('button', { name: 'Повернути з архіву' }));
        await waitFor(() => expect(ordersApi.unarchive).toHaveBeenCalledWith(12));
        expect(await screen.findByText('№ 12 повернуто з архіву')).toBeVisible();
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
        expect(screen.queryByText(/Кожен етап - чверть пакета/)).not.toBeInTheDocument();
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
        expect(await screen.findByText(/Кожен етап - чверть пакета/)).toBeInTheDocument();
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

    it('adds the «Упаковано» column only once a pack is packed («ЗВ-3»)', async () => {
        renderPage(orderDetail());
        expect(await screen.findByRole('columnheader', { name: 'Зібрано' })).toBeInTheDocument();
        expect(screen.queryByRole('columnheader', { name: 'Упаковано' })).not.toBeInTheDocument();
        cleanup();

        renderPage(
            orderDetail({
                items: [orderItem({ counts: { printed: 0, ready: 6, packed: 4 } })],
            }),
        );
        expect(await screen.findByRole('columnheader', { name: 'Упаковано' })).toBeInTheDocument();
    });

    describe('«ЗВ-2b»: the stage table counts what the bar counts', () => {
        const COLUMN_LINE =
            'Кожна колонка — скільки пакетів пройшло цей етап. Де пакети зараз — на смузі вище.';

        /** The items table's headers, and each body or foot row as header → number. */
        async function itemsTable() {
            const header = await screen.findByRole('columnheader', { name: 'Виріб' });
            const table = header.closest('table')!;
            const headers = within(table)
                .getAllByRole('columnheader')
                .map((h) => h.textContent ?? '');
            const rows = within(table)
                .getAllByRole('row')
                .slice(1)
                .map((row) => {
                    const cells = within(row).getAllByRole('cell');
                    const out: Record<string, number> = {};
                    headers.slice(1).forEach((header, i) => {
                        if (header === 'Виконано') return;
                        out[header] = Number((cells[i]?.textContent ?? '').replace(/\D/g, ''));
                    });
                    return out;
                });
            return { headers, rows };
        }

        /** Holder, soldering and «ВТК» ticked; welding is not scanned. 120 labelled for 100 ordered. */
        const ROUTE = ['assembled', 'soldered', 'ready'];
        const BAR = {
            quantity: 100,
            done: 80,
            waiting: [
                { stage: 'assembled', next: 'soldered', packs: 5 },
                { stage: 'soldered', next: 'ready', packs: 15 },
            ],
            idle: 0,
            passed: { assembled: 100, soldered: 95, ready: 80 },
            packed: 0,
        };
        const OVER_PRINTED = orderItem({
            quantity: 100,
            counts: { printed: 5, assembled: 20, soldered: 15, ready: 80 },
            passed: { assembled: 115, welded: 95, soldered: 95, testing: 80 },
            ready: 80,
            percent: 91.7,
            bar: BAR,
        });

        function shortRoute(items = [OVER_PRINTED]) {
            return orderDetail({
                total: items.reduce((sum, item) => sum + item.quantity, 0),
                route_full: false,
                route_stages: ROUTE,
                route_words: 'Збірка · Паяння · ВТК',
                unscanned_words: 'Зварювання',
                bar: BAR,
                items,
            });
        }

        it("a three-stage route has three stage columns under the bar's words", async () => {
            renderPage(shortRoute());
            const { headers } = await itemsTable();
            expect(headers).toEqual([
                'Виріб',
                'Замовлено',
                'Виконано',
                'Надруковано',
                'Холдер',
                'Спаяно',
                'ВТК',
            ]);
            // No column for the unticked welding, and none of the occupancy words.
            for (const old of ['Зварено', 'Зібрано', 'Готово']) {
                expect(screen.queryByRole('columnheader', { name: old })).not.toBeInTheDocument();
            }
            expect(screen.getByText(COLUMN_LINE)).toBeInTheDocument();
        });

        it('an over-printed article: «Надруковано» is the real count, the stages are capped like the bar', async () => {
            renderPage(shortRoute());
            const { rows } = await itemsTable();
            expect(rows[0]).toEqual({
                Замовлено: 100,
                Надруковано: 120,
                Холдер: 100,
                Спаяно: 95,
                ВТК: 80,
            });
        });

        it('after «Надруковано» a row never rises left to right, «Упаковано» and «Відправлено» included', async () => {
            const packed = orderItem({
                ...OVER_PRINTED,
                battery_id: 8,
                article: 'PRO-8S4P-21700-EVE50E',
                // 90 packed of 80 through «ВТК» on the bar: the bar holds packing under done.
                packed: 90,
                bar: { ...BAR, packed: 80 },
                shipped: 50,
            });
            renderPage(shortRoute([OVER_PRINTED, packed]));
            const { headers, rows } = await itemsTable();
            expect(headers).toContain('Упаковано');
            expect(headers.at(-1)).toBe('Відправлено');
            const funnel = headers.slice(headers.indexOf('Надруковано') + 1);
            for (const row of rows.slice(0, 2)) {
                const values = funnel.map((header) => row[header] ?? 0);
                values.slice(1).forEach((value, i) => {
                    expect(value).toBeLessThanOrEqual(values[i] ?? 0);
                });
            }
        });

        it('the foot row sums the very numbers the cells show', async () => {
            const second = orderItem({
                ...OVER_PRINTED,
                battery_id: 8,
                article: 'PRO-8S4P-21700-EVE50E',
                counts: { assembled: 10, ready: 30 },
                bar: { ...BAR, passed: { assembled: 40, soldered: 30, ready: 30 } },
            });
            renderPage(shortRoute([OVER_PRINTED, second]));
            const { rows } = await itemsTable();
            expect(rows[2]).toEqual({
                Замовлено: 200,
                Надруковано: 160,
                Холдер: 140,
                Спаяно: 125,
                ВТК: 110,
            });
        });

        it('«Відправлено» stands once a truck has left; what is owed is no column', async () => {
            renderPage(shortRoute([orderItem({ ...OVER_PRINTED, shipped: 60, remaining: 40 })]));
            const { headers, rows } = await itemsTable();
            expect(headers.at(-1)).toBe('Відправлено');
            expect(rows[0]).toMatchObject({ Відправлено: 60 });
            expect(
                screen.queryByRole('columnheader', { name: 'Залишилось' }),
            ).not.toBeInTheDocument();
        });

        it('an item without `bar` reads `item.passed` for the four work stages', async () => {
            renderPage(
                orderDetail({
                    items: [
                        orderItem({
                            counts: { printed: 10, assembled: 4, ready: 6 },
                            passed: { assembled: 10, welded: 6, soldered: 6, testing: 6 },
                        }),
                    ],
                }),
            );
            const { headers, rows } = await itemsTable();
            expect(headers).toEqual([
                'Виріб',
                'Замовлено',
                'Надруковано',
                'Холдер',
                'Зварено',
                'Спаяно',
                'ВТК',
            ]);
            expect(rows[0]).toMatchObject({ Надруковано: 20, Холдер: 10, Зварено: 6, ВТК: 6 });
        });

        it('an item without `bar` and `passed` keeps the occupancy columns, with no line under them', async () => {
            renderPage(orderDetail({ items: [orderItem({ counts: { printed: 10, ready: 6 } })] }));
            const { headers, rows } = await itemsTable();
            expect(headers).toEqual([
                'Виріб',
                'Замовлено',
                'Надруковано',
                'Зібрано',
                'Зварено',
                'Спаяно',
                'Готово',
            ]);
            expect(rows[0]).toMatchObject({ Надруковано: 10, Готово: 6 });
            expect(screen.queryByText(COLUMN_LINE)).not.toBeInTheDocument();
        });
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
        await user.type(screen.getByLabelText('Довеземо до'), '15.10.2026');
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
        await user.type(screen.getByLabelText('Довеземо до'), '01.09.2026');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Дата довезення не може бути в минулому',
        );
    });
});

/** «ЗВ-1»: 500 ready of 1 500, 300 already gone; the second article not started. */
function shippingDetail(overrides: Partial<OrderDetail> = {}): OrderDetail {
    return orderDetail({
        items: [
            orderItem({
                item_id: 41,
                made: 500,
                ready: 500,
                shipped: 300,
                on_shelf: 200,
                remaining: 1200,
                sendable: 200,
            }),
            orderItem({
                item_id: 42,
                battery_id: 8,
                article: '8S4P',
                quantity: 200,
                shipped: 0,
                on_shelf: 0,
                remaining: 200,
                sendable: 0,
            }),
        ],
        total: 1700,
        shipped: 300,
        on_shelf: 200,
        remaining: 1400,
        acts: {
            may_edit: true,
            may_cancel: true,
            may_ship: false,
            ship_refusal: null,
            may_send: true,
            send_refusal: null,
            may_void: true,
        },
        shipments: [
            {
                id: 5,
                item_id: 41,
                article: 'PRO-3S4P-21700-EVE50E',
                quantity: 300,
                shipped_at: '2026-11-14T10:00:00+02:00',
                shipped_by_name: 'Директор Заводу',
                note: 'машина АА1234',
                voided_at: null,
                voided_by_name: null,
                void_reason: null,
            },
        ],
        ...overrides,
    });
}

const FIRST = 'PRO-3S4P-21700-EVE50E: скільки відправляємо';

describe('OrderPage — shipments («ЗВ-1»)', () => {
    beforeEach(() => {
        vi.mocked(ordersApi.sendShipment).mockReset();
        vi.mocked(ordersApi.voidShipment).mockReset();
        vi.mocked(ordersApi.attachWaybill).mockReset();
    });

    it('prefills what may leave, caps the field at the shelf and sends only the lines above zero', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.sendShipment).mockResolvedValue({
            order: shippingDetail(),
            truck: { id: 70, number: 2 },
        });
        renderPage(shippingDetail());

        await user.click(await screen.findByRole('button', { name: 'Нова відправка' }));
        // The whole-order button belongs to an older server only.
        expect(screen.queryByRole('button', { name: 'Відвантажено' })).not.toBeInTheDocument();
        const form = screen.getByRole('form', { name: 'Нова відправка' });
        expect(within(form).getByText(/на полиці 200/)).toBeInTheDocument();
        expect(screen.getByLabelText(FIRST)).toHaveValue(200);
        expect(screen.getByLabelText('8S4P: скільки відправляємо')).toBeDisabled();

        await user.clear(screen.getByLabelText(FIRST));
        await user.type(screen.getByLabelText(FIRST), '999');
        expect(screen.getByLabelText(FIRST)).toHaveValue(200);

        await user.clear(screen.getByLabelText(FIRST));
        await user.type(screen.getByLabelText(FIRST), '150');
        await user.type(screen.getByLabelText('Примітка до відправки'), 'машина ВВ5678');
        await user.click(within(form).getByRole('button', { name: 'Відправити' }));

        await waitFor(() =>
            expect(ordersApi.sendShipment).toHaveBeenCalledWith(12, {
                lines: [{ item_id: 41, quantity: 150 }],
                note: 'машина ВВ5678',
                waybill_number: null,
            }),
        );
        // No file picked: nothing is sent after the truck.
        expect(ordersApi.attachWaybill).not.toHaveBeenCalled();
        expect(await screen.findByRole('button', { name: 'Нова відправка' })).toBeInTheDocument();
    });

    it('a refused truck keeps the form as typed and says the server sentence', async () => {
        const user = userEvent.setup();
        const sentence =
            'PRO-3S4P-21700-EVE50E: готових 500, відправлено 300 — ще 200 можна відправити, 50 ні; спершу скани ВТК';
        vi.mocked(ordersApi.sendShipment).mockRejectedValue(
            new ApiError(409, { detail: sentence }),
        );
        renderPage(shippingDetail());

        await user.click(await screen.findByRole('button', { name: 'Нова відправка' }));
        await user.click(screen.getByRole('button', { name: 'Відправити' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
        expect(screen.getByRole('form', { name: 'Нова відправка' })).toBeInTheDocument();
        expect(screen.getByLabelText(FIRST)).toHaveValue(200);
    });

    it('lists every truck; «Скасувати» takes a reason and asks with it before the void', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.voidShipment).mockResolvedValue(shippingDetail());
        renderPage(shippingDetail());

        const list = await screen.findByRole('list', { name: 'Відправки' });
        expect(list).toHaveTextContent(
            /Директор Заводу · PRO-3S4P-21700-EVE50E × 300 · машина АА1234/,
        );
        await user.click(within(list).getByRole('button', { name: 'Скасувати' }));
        const go = screen.getByRole('button', { name: 'Скасувати відправку' });
        expect(go).toBeDisabled();
        await user.type(screen.getByLabelText('Причина скасування відправки'), 'Машина не поїхала');
        await user.click(go);

        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('Причина: Машина не поїхала.');
        expect(ordersApi.voidShipment).not.toHaveBeenCalled();
        await user.click(within(dialog).getByRole('button', { name: 'Скасувати відправку' }));
        await waitFor(() =>
            expect(ordersApi.voidShipment).toHaveBeenCalledWith(12, 5, 'Машина не поїхала'),
        );
    });

    it('the partner reads the trucks, the voided one with its reason, and gets no acts', async () => {
        renderPage(
            shippingDetail({
                acts: {
                    may_edit: true,
                    may_cancel: false,
                    may_ship: false,
                    ship_refusal: null,
                    may_send: false,
                    send_refusal: null,
                    may_void: false,
                },
                shipments: [
                    {
                        id: 6,
                        item_id: 41,
                        article: 'PRO-3S4P-21700-EVE50E',
                        quantity: 100,
                        shipped_at: '2026-11-14T12:00:00+02:00',
                        shipped_by_name: 'Директор Заводу',
                        note: null,
                        voided_at: '2026-11-14T13:00:00+02:00',
                        voided_by_name: 'Мельник Олег',
                        void_reason: 'Помилилися кількістю',
                    },
                ],
            }),
        );
        const list = await screen.findByRole('list', { name: 'Відправки' });
        expect(list).toHaveTextContent(/Скасовано .* · Мельник Олег: Помилилися кількістю/);
        expect(within(list).queryByRole('button')).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Нова відправка' })).not.toBeInTheDocument();
        expect(screen.getByText('Відправлено 300 з 1 700 · залишилось 1 400')).toBeInTheDocument();
    });

    it('says why nothing can leave, in the server words', async () => {
        const refusal = 'На полиці немає готових виробів для відправки — спершу скани ВТК';
        renderPage(
            shippingDetail({
                acts: {
                    may_edit: true,
                    may_cancel: true,
                    may_ship: false,
                    ship_refusal: null,
                    may_send: false,
                    send_refusal: refusal,
                    may_void: true,
                },
                shipments: [],
            }),
        );
        expect(await screen.findByText(refusal)).toBeInTheDocument();
        expect(screen.getByText('Відправок ще не було.')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Нова відправка' })).not.toBeInTheDocument();
    });
});

const WAYBILL_ACTS: OrderDetail['acts'] = {
    may_edit: true,
    may_cancel: true,
    may_ship: false,
    ship_refusal: null,
    may_send: true,
    send_refusal: null,
    may_void: true,
    may_waybill: true,
    may_delete_waybill_file: true,
};

const WAYBILL_SCAN: OrderFile = {
    id: 9,
    kind: 'waybill',
    truck_id: 72,
    filename: 'ttn-0123456.pdf',
    content_type: 'application/pdf',
    size_bytes: 48_000,
    uploaded_by_name: 'Офіс Накладних',
    uploaded_at: '2026-11-15T09:00:00+02:00',
};

function truckRow(overrides: Partial<OrderShipment> = {}): OrderShipment {
    return {
        id: 5,
        truck_id: 71,
        truck_number: 1,
        item_id: 41,
        article: 'PRO-3S4P-21700-EVE50E',
        quantity: 300,
        shipped_at: '2026-11-14T10:00:00+02:00',
        shipped_by_name: 'Директор Заводу',
        note: 'машина АА1234',
        voided_at: null,
        voided_by_name: null,
        void_reason: null,
        ...overrides,
    };
}

function truck(overrides: Partial<OrderTruck> = {}): OrderTruck {
    return {
        id: 71,
        number: 1,
        sent_at: '2026-11-14T10:00:00+02:00',
        sent_by_name: 'Директор Заводу',
        note: 'машина АА1234',
        waybill_number: null,
        waybill_by_name: null,
        waybill_at: null,
        voided: false,
        rows: [truckRow()],
        files: [],
        ...overrides,
    };
}

/** «ЗВ-6»: truck № 2 carries its waybill number and a scan; truck № 1 owes both. */
function truckDetail(overrides: Partial<OrderDetail> = {}): OrderDetail {
    const second = truckRow({
        id: 6,
        truck_id: 72,
        truck_number: 2,
        quantity: 100,
        shipped_at: '2026-11-15T08:30:00+02:00',
        note: null,
    });
    return shippingDetail({
        acts: WAYBILL_ACTS,
        shipments: [second, truckRow()],
        trucks: [
            truck({
                id: 72,
                number: 2,
                sent_at: second.shipped_at,
                note: null,
                waybill_number: '0123456',
                waybill_by_name: 'Директор Заводу',
                waybill_at: second.shipped_at,
                rows: [second],
                files: [WAYBILL_SCAN],
            }),
            truck(),
        ],
        without_waybill: 1,
        ...overrides,
    });
}

const pdf = (name: string) => new File(['%PDF-1.4'], name, { type: 'application/pdf' });

describe('OrderPage — a truck and its waybill («ЗВ-6»)', () => {
    beforeEach(() => {
        vi.mocked(ordersApi.sendShipment).mockReset();
        vi.mocked(ordersApi.setWaybill).mockReset();
        vi.mocked(ordersApi.attachWaybill).mockReset();
        vi.mocked(ordersApi.voidWaybill).mockReset();
    });

    it('draws every truck newest first with its waybill, and counts the trucks that owe one', async () => {
        renderPage(truckDetail());
        const list = await screen.findByRole('list', { name: 'Відправки' });
        const second = within(list).getByRole('listitem', { name: 'Відправка № 2' });
        const first = within(list).getByRole('listitem', { name: 'Відправка № 1' });
        expect(second.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
            Node.DOCUMENT_POSITION_FOLLOWING,
        );
        expect(second).toHaveTextContent(/^Відправка № 2 · .+ · Директор Заводу/);
        expect(second).toHaveTextContent('PRO-3S4P-21700-EVE50E × 100');
        expect(second).toHaveTextContent('ТТН № 0123456');
        expect(within(second).getByText('ttn-0123456.pdf')).toBeInTheDocument();
        expect(within(second).getByRole('button', { name: 'Змінити номер' })).toBeInTheDocument();
        expect(first).toHaveTextContent('машина АА1234');
        expect(first).toHaveTextContent('ТТН не додано');
        expect(within(first).getByRole('button', { name: 'Додати ТТН' })).toBeInTheDocument();
        expect(within(first).getByRole('button', { name: 'Додати файл' })).toBeInTheDocument();
        expect(screen.getByText(/· без ТТН: 1$/)).toHaveTextContent(/^Відправлено 300 з /);
    });

    it('sends the waybill number with the truck, then its file to the truck the answer names', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.sendShipment).mockResolvedValue({
            order: truckDetail(),
            truck: { id: 73, number: 3 },
        });
        vi.mocked(ordersApi.attachWaybill).mockResolvedValue(WAYBILL_SCAN);
        renderPage(truckDetail());

        await user.click(await screen.findByRole('button', { name: 'Нова відправка' }));
        const form = screen.getByRole('form', { name: 'Нова відправка' });
        expect(within(form).getByText('Номер машини, водій. До 300 символів')).toBeInTheDocument();
        expect(within(form).getByText("Необов'язково. До 40 символів")).toBeInTheDocument();
        expect(within(form).getByText('PDF або фото, до 10 МБ')).toBeInTheDocument();
        await user.type(within(form).getByLabelText('Номер ТТН'), ' 0123999 ');
        const scan = pdf('ttn-0123999.pdf');
        await user.upload(within(form).getByLabelText('Файл ТТН'), scan);
        expect(form).toHaveTextContent('ttn-0123999.pdf');
        await user.click(within(form).getByRole('button', { name: 'Відправити' }));

        await waitFor(() => expect(ordersApi.attachWaybill).toHaveBeenCalledWith(12, 73, scan));
        expect(ordersApi.sendShipment).toHaveBeenCalledWith(12, {
            lines: [{ item_id: 41, quantity: 200 }],
            note: null,
            waybill_number: '0123999',
        });
        expect(await screen.findByRole('button', { name: 'Нова відправка' })).toBeInTheDocument();
        expect(screen.queryByRole('alert')).toBeNull();
    });

    it('a file the server refuses never un-sends the truck: both outcomes are said, the file offered again', async () => {
        const user = userEvent.setup();
        const third = truck({
            id: 73,
            number: 3,
            note: null,
            rows: [truckRow({ id: 7, truck_id: 73, truck_number: 3, quantity: 200, note: null })],
        });
        const after = truckDetail({
            trucks: [third, ...(truckDetail().trucks ?? [])],
            without_waybill: 2,
        });
        vi.mocked(ordersApi.sendShipment).mockResolvedValue({
            order: after,
            truck: { id: 73, number: 3 },
        });
        vi.mocked(ordersApi.attachWaybill).mockRejectedValue(
            new ApiError(422, { detail: 'Файл має бути PDF, зображенням або документом Office' }),
        );
        renderPage(truckDetail());
        vi.mocked(ordersApi.get).mockResolvedValue(after);

        await user.click(await screen.findByRole('button', { name: 'Нова відправка' }));
        const form = screen.getByRole('form', { name: 'Нова відправка' });
        await user.upload(within(form).getByLabelText('Файл ТТН'), pdf('scan.pdf'));
        await user.click(within(form).getByRole('button', { name: 'Відправити' }));

        const row = await screen.findByRole('listitem', { name: 'Відправка № 3' });
        expect(await within(row).findByRole('alert')).toHaveTextContent(
            'Відправку № 3 записано. Файл ТТН не додано: Файл має бути PDF, зображенням або документом Office.',
        );
        expect(within(row).getByRole('button', { name: 'Додати файл' })).toBeInTheDocument();
        expect(screen.queryByRole('form', { name: 'Нова відправка' })).toBeNull();
    });

    it('a file over 10 MB is refused in the form, before anything is sent', async () => {
        const user = userEvent.setup();
        renderPage(truckDetail());
        await user.click(await screen.findByRole('button', { name: 'Нова відправка' }));
        const form = screen.getByRole('form', { name: 'Нова відправка' });
        const big = pdf('big.pdf');
        Object.defineProperty(big, 'size', { value: 10 * 1024 * 1024 + 1 });
        await user.upload(within(form).getByLabelText('Файл ТТН'), big);

        expect(within(form).getByRole('alert')).toHaveTextContent(
            'big.pdf: Файл більший за 10 МБ. Зменшіть його або сфотографуйте ТТН.',
        );
        expect(within(form).queryByRole('button', { name: 'Прибрати файл' })).toBeNull();
        expect(ordersApi.sendShipment).not.toHaveBeenCalled();
    });

    it('adds a number later, changes it and clears it', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.setWaybill).mockResolvedValue(truckDetail());
        renderPage(truckDetail());

        const first = await screen.findByRole('listitem', { name: 'Відправка № 1' });
        await user.click(within(first).getByRole('button', { name: 'Додати ТТН' }));
        await user.type(within(first).getByLabelText('Номер ТТН'), 'АБ-55');
        await user.click(within(first).getByRole('button', { name: 'Зберегти номер' }));
        await waitFor(() => expect(ordersApi.setWaybill).toHaveBeenCalledWith(12, 71, 'АБ-55'));

        const second = screen.getByRole('listitem', { name: 'Відправка № 2' });
        await user.click(within(second).getByRole('button', { name: 'Змінити номер' }));
        const field = within(second).getByLabelText('Номер ТТН');
        expect(field).toHaveValue('0123456');
        await user.clear(field);
        await user.click(within(second).getByRole('button', { name: 'Зберегти номер' }));
        await waitFor(() => expect(ordersApi.setWaybill).toHaveBeenCalledWith(12, 72, null));
    });

    it('a scan is added through its truck and taken off with its reason, never deleted', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.attachWaybill).mockResolvedValue(WAYBILL_SCAN);
        vi.mocked(ordersApi.voidWaybill).mockResolvedValue({
            ...WAYBILL_SCAN,
            voided_at: '2026-11-15T10:00:00+02:00',
            voided_by_name: 'Офіс Накладних',
            void_reason: 'Не та накладна',
        });
        renderPage(truckDetail());

        const first = await screen.findByRole('listitem', { name: 'Відправка № 1' });
        const scan = pdf('ttn-1.pdf');
        await user.upload(within(first).getByLabelText('Файл ТТН відправки № 1'), scan);
        await waitFor(() => expect(ordersApi.attachWaybill).toHaveBeenCalledWith(12, 71, scan));

        const second = screen.getByRole('listitem', { name: 'Відправка № 2' });
        await user.click(
            within(second).getByRole('button', { name: 'Прибрати файл ttn-0123456.pdf' }),
        );
        const take = within(second).getByRole('button', { name: 'Прибрати файл' });
        expect(take).toBeDisabled();
        await user.type(
            within(second).getByLabelText('Чому прибираєте «ttn-0123456.pdf»'),
            'Не та накладна',
        );
        await user.click(take);
        await waitFor(() =>
            expect(ordersApi.voidWaybill).toHaveBeenCalledWith(12, 72, 9, 'Не та накладна'),
        );
    });

    it('a scan taken off stays listed, struck through, with who and why, and still opens', async () => {
        renderPage(
            truckDetail({
                trucks: [
                    truck({
                        id: 72,
                        number: 2,
                        waybill_number: null,
                        files: [
                            {
                                ...WAYBILL_SCAN,
                                voided_at: '2026-11-15T10:00:00+02:00',
                                voided_by_name: 'Офіс Накладних',
                                void_reason: 'Не та накладна',
                            },
                        ],
                    }),
                    truck(),
                ],
            }),
        );
        const second = await screen.findByRole('listitem', { name: 'Відправка № 2' });
        expect(within(second).getByText('ttn-0123456.pdf')).toHaveClass('line-through');
        expect(second).toHaveTextContent(/Прибрано .* · Офіс Накладних: Не та накладна/);
        // A scan taken off is no paper: the truck owes its waybill again.
        expect(second).toHaveTextContent('ТТН не додано');
        expect(
            within(second).getByRole('button', { name: 'Завантажити ttn-0123456.pdf' }),
        ).toBeInTheDocument();
        expect(within(second).queryByRole('button', { name: /^Прибрати файл/ })).toBeNull();
    });

    it('a truck whose every row is voided says so and keeps its waybill; a shipped order keeps its scans', async () => {
        renderPage(
            truckDetail({
                acts: { ...WAYBILL_ACTS, may_send: false, may_delete_waybill_file: false },
                trucks: [
                    truck({
                        id: 72,
                        number: 2,
                        voided: true,
                        waybill_number: '0123456',
                        rows: [
                            truckRow({
                                id: 6,
                                truck_id: 72,
                                truck_number: 2,
                                voided_at: '2026-11-15T09:30:00+02:00',
                                voided_by_name: 'Мельник Олег',
                                void_reason: 'Машина не поїхала',
                            }),
                        ],
                        files: [WAYBILL_SCAN],
                    }),
                    truck(),
                ],
            }),
        );
        const second = await screen.findByRole('listitem', { name: 'Відправка № 2' });
        expect(second).toHaveTextContent(/^Відправку № 2 скасовано/);
        expect(second).toHaveTextContent('ТТН № 0123456');
        expect(second).toHaveTextContent(/Скасовано .* · Мельник Олег: Машина не поїхала/);
        expect(
            within(second).getByRole('button', { name: 'Завантажити ttn-0123456.pdf' }),
        ).toBeInTheDocument();
        expect(within(second).queryByRole('button', { name: /^Прибрати файл/ })).toBeNull();
        expect(within(second).queryByRole('button', { name: 'Додати файл' })).toBeNull();
    });

    it('a cancelled order reads its trucks and their waybills and takes none', async () => {
        renderPage(
            truckDetail({
                acts: {
                    ...WAYBILL_ACTS,
                    may_send: false,
                    may_void: false,
                    may_waybill: false,
                    may_delete_waybill_file: false,
                },
            }),
        );
        const list = await screen.findByRole('list', { name: 'Відправки' });
        expect(list).toHaveTextContent('ТТН № 0123456');
        expect(
            within(list).queryByRole('button', {
                name: /^(Додати ТТН|Змінити номер|Додати файл|Прибрати файл|Скасувати)/,
            }),
        ).toBeNull();
        expect(
            within(list).getByRole('button', { name: 'Завантажити ttn-0123456.pdf' }),
        ).toBeInTheDocument();
    });
});

describe('OrderPage — a shipped order goes on («ЗВ-7»)', () => {
    const shipped = {
        status: 'shipped' as const,
        shipped_at: '2026-10-05T15:00:00+03:00',
        shipped_by_name: 'Мельник Олег',
        shipped_stage: 'ready',
    };

    it('«Продовжити замовлення» stands among the acts and opens the correction', async () => {
        const user = userEvent.setup();
        const { onEdit } = renderPage(
            orderDetail({
                ...shipped,
                acts: {
                    may_edit: false,
                    may_cancel: false,
                    may_ship: false,
                    ship_refusal: null,
                    may_continue: true,
                },
            }),
        );
        await user.click(await screen.findByRole('button', { name: 'Продовжити замовлення' }));
        expect(onEdit).toHaveBeenCalled();
        expect(screen.queryByRole('button', { name: 'Виправити' })).not.toBeInTheDocument();
    });

    it('without the right, or from an older server, there is no such button', async () => {
        renderPage(
            orderDetail({
                ...shipped,
                acts: { may_edit: false, may_cancel: false, may_ship: false, ship_refusal: null },
            }),
        );
        expect(await screen.findByText(/Відвантажено .* · Мельник Олег/)).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Продовжити замовлення' }),
        ).not.toBeInTheDocument();
    });
});
