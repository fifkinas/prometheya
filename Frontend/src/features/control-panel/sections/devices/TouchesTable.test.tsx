/**
 * «Дотики за 14 днів»: a read that fails does not take the fortnight's numbers
 * off the screen.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { devicesApi, type TableTouches } from '@/api/devices.api';

import TouchesTable from './TouchesTable';

vi.mock('@/api/devices.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/devices.api')>();
    return { ...actual, devicesApi: { getTouches: vi.fn() } };
});

const TABLE: TableTouches = {
    code: 'a1_0',
    label: 'Збирання 1',
    days: [{ day: '2026-11-03', touches: 41, phone_opens: 7 }],
};

function renderTable() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <TouchesTable />
        </QueryClientProvider>,
    );
    return client;
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('TouchesTable', () => {
    it('keeps the numbers a failed refetch could not replace, and says so', async () => {
        vi.mocked(devicesApi.getTouches).mockResolvedValue([TABLE]);
        const client = renderTable();
        expect(await screen.findByText('41 / 7')).toBeInTheDocument();

        vi.mocked(devicesApi.getTouches).mockRejectedValue(new ApiError(502, null));
        await client.refetchQueries();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Дотики не оновилися, показано останні',
        );
        expect(screen.getByText('41 / 7')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });

    it('says a first read that failed, with the way to try again', async () => {
        vi.mocked(devicesApi.getTouches).mockRejectedValue(new ApiError(502, null));
        renderTable();

        expect(await screen.findByRole('alert')).toHaveTextContent('Дотики не завантажилися');
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });
});
