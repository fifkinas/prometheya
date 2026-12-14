import { infiniteQueryOptions } from '@tanstack/react-query';

import { orderKeys } from '@/api/queryKeys';
import { shipmentsApi, type ShipmentFilter } from '@/api/shipments.api';

/** Trucks a page of the register asks for; the server takes up to 200. */
export const REGISTER_PAGE = 50;

/**
 * «Відвантаження» («ЗВ-10»): the trucks of every order, the newest first. The
 * next page is asked by the server's own cursor, so a truck sent meanwhile
 * neither repeats a row nor hides one. `summary` stands on every page and is
 * the whole filter's: the screen reads the first.
 */
export const shipmentsQuery = (filter: ShipmentFilter = {}) =>
    infiniteQueryOptions({
        queryKey: orderKeys.shipments({
            q: filter.q?.trim() ?? '',
            date_from: filter.date_from || null,
            date_to: filter.date_to || null,
            waybill: filter.waybill ?? 'any',
        }),
        queryFn: ({ pageParam }) =>
            shipmentsApi.register(filter, { limit: REGISTER_PAGE, cursor: pageParam }),
        initialPageParam: null as string | null,
        getNextPageParam: (last) => last.next_cursor,
    });
