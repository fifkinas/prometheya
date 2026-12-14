import { infiniteQueryOptions, queryOptions } from '@tanstack/react-query';

import {
    ordersApi,
    type OrderFilter,
    type OrderListStatus,
    type OrderStatus,
} from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';

/**
 * The main read of a panel tab, as ONE definition its screen and the panel's
 * prefetch both use («Р-27i», m2) — one module per API, so a screen imports
 * only the API it reads (and a test that mocks that API mocks all it needs).
 *
 * A prefetch is only worth its request if it fills the very cache entry the
 * screen then reads: the same key AND the same function. Written twice, the
 * two drift apart and the prefetched answer sits unread under a key nobody
 * asks for. So each screen spreads its builder and adds only its own polling.
 */

/** «Виробництво › Замовлення»: the list under one status filter. */
export const ordersListQuery = (status: OrderStatus) =>
    queryOptions({ queryKey: orderKeys.list(status), queryFn: () => ordersApi.list(status) });

/** Orders a page of a closed list asks for; the server takes up to 200. */
export const CLOSED_PAGE = 100;

/**
 * «Відвантажено», «Скасовано» and «Архів» («ЗВ-9»): page after page under one
 * search and one period. The answer names no total, so a full page is followed
 * by another and a short one is the last.
 */
export const closedOrdersQuery = (
    status: Exclude<OrderListStatus, 'placed'>,
    filter: OrderFilter = {},
) =>
    infiniteQueryOptions({
        queryKey: orderKeys.closed(status, {
            q: filter.q?.trim() ?? '',
            date_from: filter.date_from || null,
            date_to: filter.date_to || null,
        }),
        queryFn: ({ pageParam }) =>
            ordersApi.closedPage(status, { ...filter, limit: CLOSED_PAGE, offset: pageParam }),
        initialPageParam: 0,
        getNextPageParam: (last, pages) =>
            last.length < CLOSED_PAGE ? undefined : pages.length * CLOSED_PAGE,
    });

/** The numbers on the list's switch («ЗВ-9»). */
export const orderCountsQuery = () =>
    queryOptions({ queryKey: orderKeys.counts(), queryFn: () => ordersApi.counts() });
