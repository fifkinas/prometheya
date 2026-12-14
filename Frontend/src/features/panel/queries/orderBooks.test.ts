import { QueryClient } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ordersApi } from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import { shipmentsApi, type ShipmentRegister } from '@/api/shipments.api';
import { order } from '@/test/orders';

import { CLOSED_PAGE, closedOrdersQuery } from './orders';
import { shipmentsQuery } from './shipments';

/** The page after page reads of «ЗВ-9» and «ЗВ-10». */

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });
vi.mock('@/api/orders.api', async (original) => {
    const module = await original<typeof import('@/api/orders.api')>();
    return { ...module, ordersApi: { ...module.ordersApi, closedPage: vi.fn() } };
});
vi.mock('@/api/shipments.api', async (original) => ({
    ...(await original<typeof import('@/api/shipments.api')>()),
    shipmentsApi: { register: vi.fn(), correct: vi.fn() },
}));

const closed = vi.mocked(ordersApi.closedPage);
const register = vi.mocked(shipmentsApi.register);

beforeEach(() => {
    closed.mockReset();
    register.mockReset();
});

describe('A closed list', () => {
    const page = (n: number) => Array.from({ length: n }, (_, i) => order({ id: i + 1 }));

    it('asks for the next page after a full one, and stops at a short one', async () => {
        closed.mockResolvedValueOnce(page(CLOSED_PAGE)).mockResolvedValueOnce(page(3));
        const query = closedOrdersQuery('shipped', { q: '4' });
        const data = await client().fetchInfiniteQuery({ ...query, pages: 5 });
        expect(closed.mock.calls).toEqual([
            ['shipped', { q: '4', limit: CLOSED_PAGE, offset: 0 }],
            ['shipped', { q: '4', limit: CLOSED_PAGE, offset: CLOSED_PAGE }],
        ]);
        expect(data.pages.flat()).toHaveLength(CLOSED_PAGE + 3);
    });

    it('an empty field and no field are one list', () => {
        expect(closedOrdersQuery('shipped', { q: ' ', date_from: '' }).queryKey).toEqual(
            closedOrdersQuery('shipped').queryKey,
        );
    });
});

describe('The register', () => {
    const answer = (next: string | null): ShipmentRegister => ({
        trucks: [],
        summary: { trucks: 0, pieces: 0, without_waybill: 0 },
        next_cursor: next,
        period_default: true,
        date_from: null,
        date_to: null,
    });

    it('goes on by the server’s cursor until there is none', async () => {
        register.mockResolvedValueOnce(answer('abc')).mockResolvedValueOnce(answer(null));
        await client().fetchInfiniteQuery({ ...shipmentsQuery(), pages: 5 });
        expect(register.mock.calls.map(([, page]) => page.cursor)).toEqual([null, 'abc']);
    });

    it('keeps the trucks with and without a waybill apart', () => {
        expect(shipmentsQuery({ waybill: 'without' }).queryKey).not.toEqual(
            shipmentsQuery().queryKey,
        );
        expect(shipmentsQuery().queryKey.slice(0, 1)).toEqual([...orderKeys.all]);
    });
});
