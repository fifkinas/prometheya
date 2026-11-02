/**
 * «Пристрої» and where a device signed in from («СК-24», «СК-25»): the words
 * are the server's, and the panel only puts them on the row.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { authApi, type Device } from '@/api/authService';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import DevicesPanel from './DevicesPanel';

vi.mock('@/api/authService', () => ({
    authApi: {
        getDevices: vi.fn(),
        getPhones: vi.fn(),
        endDevice: vi.fn(),
        endOtherDevices: vi.fn(),
    },
}));

function device(over: Partial<Device>): Device {
    return {
        id: 1,
        device: 'Android · Chrome',
        ip: '10.0.0.5',
        created_at: '2026-11-01T06:00:00Z',
        last_seen_at: '2026-11-01T06:05:00Z',
        is_live: true,
        is_current: false,
        ended_at: null,
        ended_reason: null,
        ...over,
    };
}

function renderPanel(devices: Device[]) {
    vi.mocked(authApi.getDevices).mockResolvedValue(devices);
    vi.mocked(authApi.getPhones).mockResolvedValue({
        status: 'success',
        devices: [],
        requests: [],
        can_answer: false,
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>
                    <MemoryRouter>
                        <DevicesPanel />
                    </MemoryRouter>
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

describe('DevicesPanel — where a device signed in from', () => {
    it("puts the server's line on an off-plant row, without repeating its first words", async () => {
        renderPanel([
            device({ id: 1, off_plant_network: true, place_line: 'вхід не з заводу (≈ 3,2 км)' }),
        ]);
        expect(await screen.findByText('вхід не з заводу (≈ 3,2 км)')).toBeInTheDocument();
    });

    it('says «вхід не з заводу» before a line about the position alone', async () => {
        renderPanel([
            device({ id: 2, off_plant_network: true, place_line: 'геопозиція: відмовлено' }),
        ]);
        expect(
            await screen.findByText('вхід не з заводу, геопозиція: відмовлено'),
        ).toBeInTheDocument();
    });

    it('adds nothing to a row from the plant with no line', async () => {
        renderPanel([device({ id: 3, off_plant_network: false, place_line: null })]);
        expect(await screen.findByText('Android · Chrome')).toBeInTheDocument();
        expect(screen.queryByText(/вхід не з заводу/)).toBeNull();
    });
});
