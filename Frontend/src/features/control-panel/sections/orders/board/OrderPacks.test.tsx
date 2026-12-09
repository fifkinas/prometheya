import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { OrderUnitsSchema, ordersApi, type OrderUnits } from '@/api/orders.api';

import { OrderPacks } from './OrderPacks';

/**
 * The packs behind one article line of the board («ЗВ-2»): the person is a
 * column only when the server sent people (`VIEW_PRODUCTION`), a hidden one
 * reads «приховано», and a failed read names its cause and its repair.
 */

vi.mock('@/api/orders.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/orders.api')>();
    return { ...actual, ordersApi: { ...actual.ordersApi, units: vi.fn() } };
});

function page(overrides: Partial<OrderUnits> = {}): OrderUnits {
    return {
        item_id: 70,
        article: 'PRO-3S4P-21700-EVE50E',
        stage: null,
        page: 1,
        pages: 1,
        page_size: 200,
        total: 2,
        shows_people: false,
        units: [
            { serial: '0000000101', stage: 'soldered', last_scan_at: '2026-12-09T08:12:00+00:00' },
            { serial: '0000000102', stage: 'printed', last_scan_at: null },
        ],
        ...overrides,
    };
}

function renderPacks() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    return render(<OrderPacks orderId={12} itemId={70} />, { wrapper });
}

describe('OrderPacks', () => {
    beforeEach(() => {
        // A block, not an arrow's value: a function returned from beforeEach is run as its teardown.
        vi.mocked(ordersApi.units).mockReset();
    });

    it('the partner sees no person: no column, and an answer without the key parses', async () => {
        const parsed = OrderUnitsSchema.parse(page());
        vi.mocked(ordersApi.units).mockResolvedValue(parsed);
        renderPacks();

        expect(await screen.findByText('0000000101')).toBeInTheDocument();
        expect(screen.getByRole('cell', { name: 'Спаяно' })).toBeInTheDocument();
        expect(screen.getByText('ще не скановано')).toBeInTheDocument();
        expect(screen.queryByRole('columnheader', { name: 'Хто' })).not.toBeInTheDocument();
        expect(ordersApi.units).toHaveBeenCalledWith(12, { itemId: 70, stage: null, page: 1 });
    });

    it('the plant sees who scanned, a hidden person as «приховано»', async () => {
        vi.mocked(ordersApi.units).mockResolvedValue(
            page({
                shows_people: true,
                units: [
                    {
                        serial: '0000000101',
                        stage: 'soldered',
                        last_scan_at: '2026-12-09T08:12:00+00:00',
                        person: { worker_id: 5, full_name: 'Тестова Олена' },
                    },
                    {
                        serial: '0000000102',
                        stage: 'welded',
                        last_scan_at: '2026-12-09T08:20:00+00:00',
                        person: { worker_id: null, full_name: 'приховано' },
                    },
                ],
            }),
        );
        renderPacks();

        expect(await screen.findByRole('columnheader', { name: 'Хто' })).toBeInTheDocument();
        expect(screen.getByText('Тестова Олена')).toBeInTheDocument();
        expect(screen.getByText('приховано')).toBeInTheDocument();
    });

    it('filters by stage and asks the server for page one of it', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.units).mockResolvedValue(page());
        renderPacks();
        await screen.findByText('0000000101');

        await user.selectOptions(screen.getByLabelText('Етап'), 'welded');
        expect(ordersApi.units).toHaveBeenLastCalledWith(12, {
            itemId: 70,
            stage: 'welded',
            page: 1,
        });
    });

    it('a failed read names the cause and the way to try again', async () => {
        vi.mocked(ordersApi.units).mockRejectedValue(new ApiError(502, null));
        renderPacks();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Пакети не завантажились: Сервер тимчасово не відповідає',
        );
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });
});
