import { QueryClient } from '@tanstack/react-query';
import { describe, expect, it, vi } from 'vitest';

import { orderKeys, productionKeys } from '@/api/queryKeys';

import { refreshAfterOrderMove } from './orderMoves';

describe('refreshAfterOrderMove (P-221)', () => {
    it('reads the orders, every day of the floor board and every rack list again', () => {
        const client = new QueryClient();
        const spy = vi.spyOn(client, 'invalidateQueries');

        refreshAfterOrderMove(client);

        const keys = spy.mock.calls.map(([filters]) => filters?.queryKey);
        expect(keys).toEqual([
            orderKeys.all,
            productionKeys.dashboardAll(),
            productionKeys.rackAll(),
        ]);
    });

    it('the prefixes cover the board of any day and any rack', () => {
        const client = new QueryClient();
        client.setQueryData(productionKeys.dashboard('2026-12-10'), { wip: [] });
        client.setQueryData(productionKeys.rack('assembled', 7), { total: 3 });

        refreshAfterOrderMove(client);

        expect(client.getQueryState(productionKeys.dashboard('2026-12-10'))?.isInvalidated).toBe(
            true,
        );
        expect(client.getQueryState(productionKeys.rack('assembled', 7))?.isInvalidated).toBe(true);
    });
});
