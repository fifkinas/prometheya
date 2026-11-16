import type { ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ordersApi } from '@/api/orders.api';
import { orderKeys, staffKeys } from '@/api/queryKeys';
import { staffApi } from '@/api/staff.api';

import { loadPersonnelBoard, prefetchesFor, usePanelPrefetch } from './panelPrefetch';
import type { OpenTab } from './sections';

vi.mock('@/api/orders.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/orders.api')>();
    return { ...actual, ordersApi: { ...actual.ordersApi, list: vi.fn() } };
});
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: { ...actual.staffApi, getPrinters: vi.fn(), getPostDictionary: vi.fn() },
    };
});
vi.mock('@/features/personnel/PersonnelBoard', () => ({ default: () => null }));

/**
 * «Р-27i», m2: a tab approached starts its main read — into the very cache
 * entry its screen then reads — and nothing a session does not open.
 */

function setup() {
    // The app's own freshness (`main.tsx`): 30 s.
    const client = new QueryClient({
        defaultOptions: { queries: { staleTime: 30_000, retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => usePanelPrefetch(), { wrapper });
    return { client, prefetch: result.current };
}

const tab = (key: string, open: string[] = [key]): OpenTab =>
    ({ key, label: key, skeleton: 'table', parts: [], open }) as unknown as OpenTab;

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(ordersApi.list).mockResolvedValue([]);
    vi.mocked(staffApi.getPrinters).mockResolvedValue({ printers: [], label_kinds: [] } as never);
});

describe('The panel’s prefetch', () => {
    it('fills the entry «Замовлення» reads, under its opening filter', async () => {
        const { client, prefetch } = setup();
        prefetch('production', tab('orders'));
        await waitFor(() => expect(client.getQueryData(orderKeys.list('placed'))).toEqual([]));
        expect(ordersApi.list).toHaveBeenCalledWith('placed');
    });

    it('asks once while the answer is fresh, however often the tab is approached', async () => {
        const { client, prefetch } = setup();
        prefetch('production', tab('orders'));
        await waitFor(() => expect(client.getQueryData(orderKeys.list('placed'))).toBeDefined());
        prefetch('production', tab('orders'));
        prefetch('production', tab('orders'));
        expect(ordersApi.list).toHaveBeenCalledTimes(1);
    });

    it('asks nothing for a part of the tab this session does not open', () => {
        const { client, prefetch } = setup();
        // «Принтери» opened by the print matrix alone: the printers' list is shut.
        prefetch('system', tab('printers', ['matrix']));
        expect(staffApi.getPrinters).not.toHaveBeenCalled();
        expect(client.getQueryData(staffKeys.printers())).toBeUndefined();
    });

    it('asks nothing for a tab drawn from what the panel already holds', () => {
        const { prefetch } = setup();
        prefetch('overview', tab('today'));
        expect(ordersApi.list).not.toHaveBeenCalled();
        expect(prefetchesFor('overview', 'today')).toEqual({ chunk: false, read: false });
    });

    it('starts «Розподіл»’s chunk, the very import its lazy screen waits on', () => {
        expect(prefetchesFor('people', 'board')).toEqual({ chunk: true, read: false });
        expect(loadPersonnelBoard()).toBe(loadPersonnelBoard());
    });
});
