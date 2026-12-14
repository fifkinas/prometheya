import { beforeEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import { orderDetail, stockAnswer } from '@/test/orders';

import { orderDraftsApi, type DraftPayload } from './orderDrafts.api';
import { BatteryInsightSchema, orderInsightApi, TrendSchema } from './orderInsight.api';
import { OrderDetailSchema, ordersApi } from './orders.api';
import { ShipmentRegisterSchema, shipmentsApi } from './shipments.api';

/** «ЗВ-8…ЗВ-14»: what is asked of the new routes, and the shapes they answer with. */

vi.mock('@/api/client', () => ({
    api: {
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
        delete: vi.fn(),
        download: vi.fn(),
    },
}));
vi.mock('@sentry/react', () => ({ captureMessage: vi.fn() }));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const put = vi.mocked(api.put);
const envelope = (data: unknown) => ({ status: 'success', data });

beforeEach(() => {
    get.mockReset();
    post.mockReset();
    put.mockReset();
});

describe('The closed lists («ЗВ-9»)', () => {
    it('sends only the filters that were filled in, and the page', async () => {
        get.mockResolvedValue(envelope([]));
        await ordersApi.closedPage('archived', { q: '  ', limit: 50, offset: 0 });
        expect(get).toHaveBeenLastCalledWith('/api/v1/orders', {
            params: { status: 'archived', limit: 50, offset: 0 },
        });

        await ordersApi.closedPage('shipped', {
            q: ' ВІМСАП ',
            date_from: '2026-12-01',
            date_to: '2026-12-14',
            limit: 50,
            offset: 50,
        });
        expect(get).toHaveBeenLastCalledWith('/api/v1/orders', {
            params: {
                status: 'shipped',
                q: 'ВІМСАП',
                date_from: '2026-12-01',
                date_to: '2026-12-14',
                limit: 50,
                offset: 50,
            },
        });
    });

    it('exports the list it was pressed on, and the plain list as before', async () => {
        await ordersApi.exportList('placed');
        expect(api.download).toHaveBeenLastCalledWith(
            '/api/v1/orders/export.xlsx',
            'Замовлення.xlsx',
            { params: { status: 'placed' } },
        );
        await ordersApi.exportList('archived', { q: '№ 4' });
        expect(api.download).toHaveBeenLastCalledWith(
            '/api/v1/orders/export.xlsx',
            'Замовлення.xlsx',
            { params: { status: 'archived', q: '№ 4' } },
        );
    });

    it('cancels with a kind when one was picked, and without it as before', async () => {
        post.mockResolvedValue(envelope(orderDetail({ status: 'cancelled' })));
        await ordersApi.cancel(4, 'передумали');
        expect(post).toHaveBeenLastCalledWith('/api/v1/orders/4/cancel', { reason: 'передумали' });
        await ordersApi.cancel(4, '', 'mistake');
        expect(post).toHaveBeenLastCalledWith('/api/v1/orders/4/cancel', {
            reason: '',
            kind: 'mistake',
        });
    });

    it('closes by hand with the reason, archives and brings back', async () => {
        post.mockResolvedValue(envelope(orderDetail({ status: 'shipped' })));
        await ordersApi.close(4, 'Замовник прийняв 1 920 шт');
        expect(post).toHaveBeenLastCalledWith('/api/v1/orders/4/close', {
            reason: 'Замовник прийняв 1 920 шт',
        });
        await ordersApi.archive(4);
        expect(post).toHaveBeenLastCalledWith('/api/v1/orders/4/archive');
        await ordersApi.unarchive(4);
        expect(post).toHaveBeenLastCalledWith('/api/v1/orders/4/unarchive');
    });

    it('knows an order closed by hand, and one from a server without the fields', () => {
        const closed = orderDetail({
            status: 'shipped',
            cancel_kind: null,
            closed_short: true,
            close_reason: 'решту не чекає',
            unsent: [{ item_id: 4, article: 'PRO-3S4P-21700-EVE50PL-01', quantity: 90 }],
            archived_at: '2026-12-14T14:30:00+02:00',
            archived_by_name: 'Мельник Олег',
            acts: {
                may_edit: false,
                may_cancel: false,
                may_ship: false,
                ship_refusal: null,
                may_close: false,
                close_refusal: null,
                may_archive: false,
                may_unarchive: true,
            },
        });
        expect(OrderDetailSchema.parse(closed)).toEqual(closed);
        const before = orderDetail();
        expect(OrderDetailSchema.parse(before)).toEqual(before);
    });
});

const PAYLOAD: DraftPayload = {
    customer: 'ВІМСАП',
    external_number: '',
    due: '2027-01-31',
    note: '',
    lines: [
        {
            battery_id: 7,
            article: 'PRO-8S4P-21700-EVE50E-01',
            display_name: null,
            color: { bg: '#112233', fg: '#ffffff' },
            media: null,
            quantity: '1 500',
            made: 0,
        },
    ],
    token: 'f47ac10b-58cc-4372-a567-0e02b2c3d479',
    files: 0,
    saved_at: '2026-12-14T11:40:00.000Z',
};

describe('Drafts («ЗВ-8»)', () => {
    it('saves under the token, in a request that outlives the page', async () => {
        put.mockResolvedValue(
            envelope({ token: PAYLOAD.token, updated_at: '2026-12-14T13:40:02+02:00' }),
        );
        await expect(orderDraftsApi.save(PAYLOAD)).resolves.toBe('2026-12-14T13:40:02+02:00');
        expect(put).toHaveBeenCalledWith(`/api/v1/order-drafts/${PAYLOAD.token}`, PAYLOAD, {
            keepalive: true,
        });
    });

    it('sends a draft too big for a keepalive request as an ordinary one', async () => {
        put.mockResolvedValue(envelope({ token: PAYLOAD.token, updated_at: null }));
        // Two bytes a letter: 48 KB is reached at half as many of them.
        const big = { ...PAYLOAD, note: 'ш'.repeat(30_000) };
        await orderDraftsApi.save(big);
        expect(put).toHaveBeenCalledWith(expect.any(String), big, { keepalive: false });
    });

    it('opens a stored draft, and refuses one of another shape instead of half a form', async () => {
        get.mockResolvedValue(envelope(PAYLOAD));
        await expect(orderDraftsApi.get(PAYLOAD.token)).resolves.toEqual(PAYLOAD);
        get.mockResolvedValue(envelope({ ...PAYLOAD, lines: 'PRO-8S4P' }));
        await expect(orderDraftsApi.get(PAYLOAD.token)).rejects.toThrow('contract mismatch');
    });
});

describe('The register of trucks («ЗВ-10», «ЗВ-11»)', () => {
    const REGISTER = {
        trucks: [
            {
                id: 31,
                number: 2,
                sent_at: '2026-12-14T13:55:33+02:00',
                sent_by_name: 'Керівник зміни',
                note: null,
                waybill_number: null,
                scans: 0,
                rows: [
                    {
                        shipment_id: 12,
                        item_id: 4,
                        battery_id: 9,
                        article: 'PRO-3S4P-21700-EVE50PL-01',
                        quantity: 1920,
                    },
                ],
                voided_rows: [
                    {
                        shipment_id: 11,
                        item_id: 4,
                        battery_id: 9,
                        article: 'PRO-3S4P-21700-EVE50PL-01',
                        quantity: 1900,
                        voided_at: '2026-12-14T13:57:00+02:00',
                        voided_by_name: 'Керівник зміни',
                        void_reason: 'Виправлення: перерахували',
                    },
                ],
                total: 1920,
                voided: false,
                order: {
                    id: 4,
                    order_number: 'ORD-00004',
                    customer: 'ВІМСАП',
                    external_number: null,
                    status: 'placed',
                },
            },
        ],
        summary: { trucks: 1, pieces: 1920, without_waybill: 1 },
        next_cursor: null,
        period_default: true,
        date_from: '2026-11-15',
        date_to: null,
    };

    it('reads the register by its filter and the server’s own cursor', async () => {
        expect(ShipmentRegisterSchema.parse(REGISTER)).toEqual(REGISTER);
        get.mockResolvedValue(envelope(REGISTER));
        await shipmentsApi.register({}, { limit: 50, cursor: null });
        expect(get).toHaveBeenLastCalledWith('/api/v1/shipments', { params: { limit: 50 } });
        await shipmentsApi.register(
            { q: '20450', waybill: 'without', date_from: '2026-12-01' },
            { limit: 50, cursor: 'abc' },
        );
        expect(get).toHaveBeenLastCalledWith('/api/v1/shipments', {
            params: {
                q: '20450',
                date_from: '2026-12-01',
                waybill: 'without',
                limit: 50,
                cursor: 'abc',
            },
        });
    });

    it('sends a correction to the truck and takes the whole order back', async () => {
        put.mockResolvedValue(envelope(orderDetail({ id: 4 })));
        const body = { items: [{ battery_id: 9, count: 1900 }], reason: 'перерахували' };
        const order = await shipmentsApi.correct(31, body);
        expect(put).toHaveBeenCalledWith('/api/v1/shipments/31', body);
        expect(order.id).toBe(4);
    });
});

describe('The trend and the battery’s page («ЗВ-13», «ЗВ-14»)', () => {
    const counts = { now: 45, prev: 0, prev_whole: 12, last_worked: null };

    it('asks for one period and knows its answer', async () => {
        const trend = {
            period: 'day' as const,
            spans: {
                now: { from: '2026-12-14T00:00:00+02:00', to: '2026-12-14T14:05:00+02:00' },
                prev: { from: '2026-12-13T00:00:00+02:00', to: '2026-12-13T14:05:00+02:00' },
                prev_whole: { from: '2026-12-13T00:00:00+02:00', to: '2026-12-14T00:00:00+02:00' },
            },
            plant: { ...counts, last_worked: { date: '2026-12-12', count: 60, whole: 160 } },
            orders: [
                {
                    ...counts,
                    order_id: 4,
                    items: [{ ...counts, item_id: 4, battery_id: 9, article: 'PRO-3S4P' }],
                },
            ],
        };
        expect(TrendSchema.parse(trend)).toEqual(trend);
        get.mockResolvedValue(envelope(trend));
        await orderInsightApi.trend('day');
        expect(get).toHaveBeenCalledWith('/api/v1/order-insight/trend', {
            params: { period: 'day' },
        });
    });

    it('knows a page with every block filled, and one with nothing but reasons', () => {
        const card = {
            id: 9,
            article: 'PRO-3S4P-21700-EVE50PL-01',
            display_name: null,
            color: null,
            cell_code: 'EVE50PL',
            is_active: true,
            media: { photo: null, model3d: null, model3d_thumb: null },
        };
        const totals = { ordered: 2010, ready: 1920, sent: 1920, on_shelf: 0, left: 90 };
        const full = {
            at: '2026-12-14T14:05:00+02:00',
            card,
            orders: {
                data: {
                    orders: [
                        {
                            ...totals,
                            order_id: 4,
                            order_number: 'ORD-00004',
                            customer: 'ВІМСАП',
                            external_number: null,
                            due_date: '2026-12-31',
                            item_id: 4,
                            stages: [{ stage: 'assembled', word: 'Холдер', count: 1920 }],
                        },
                    ],
                    totals,
                },
                why: null,
            },
            tempo: {
                data: {
                    days: 7,
                    stages: [
                        {
                            stage: 'assembled' as const,
                            scans: 400,
                            per_hour: 200,
                            seconds: 18,
                            why: null,
                            norm: 180,
                            norm_why: null,
                        },
                        {
                            stage: 'welded' as const,
                            scans: 0,
                            per_hour: null,
                            seconds: null,
                            why: 'no_scans' as const,
                            norm: null,
                            norm_why: 'norm_hidden' as const,
                        },
                    ],
                },
                why: null,
            },
            made: {
                data: {
                    today: 45,
                    yesterday_same_time: 0,
                    days: [{ date: '2026-12-14', count: 45 }],
                },
                why: null,
            },
            scrap: {
                data: {
                    days: 30,
                    defects: 2,
                    total: 400,
                    share: 0.5,
                    reasons: [{ reason: 'Непропай', count: 2 }],
                },
                why: null,
            },
            stock: { data: stockAnswer(), why: null },
            people: {
                data: [
                    {
                        worker_id: null,
                        full_name: null,
                        post_label: null,
                        stages: [{ stage: 'assembled', packs: 45 }],
                    },
                ],
                why: null,
            },
        };
        expect(BatteryInsightSchema.parse(full)).toEqual(full);

        const empty = {
            ...full,
            orders: { data: null, why: 'not_ordered' },
            tempo: { data: null, why: 'no_scans' },
            scrap: { data: null, why: 'no_scrap' },
            stock: { data: null, why: 'no_bom' },
            people: { data: null, why: 'no_right' },
        };
        expect(BatteryInsightSchema.parse(empty)).toEqual(empty);
    });
});
