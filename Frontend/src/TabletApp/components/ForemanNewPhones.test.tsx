/**
 * «Нові телефони» on the foreman's panel («СК-30»): the holder's own people as the
 * route answers them, the answer through the foreman's route, nothing when quiet.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { foremanApi } from '@/api/foreman.api';
import { ToastProvider } from '@/components/ui';

import ForemanNewPhones from './ForemanNewPhones';

vi.mock('@/api/foreman.api', () => ({
    foremanApi: { getDeviceRequests: vi.fn(), answerDeviceRequest: vi.fn() },
}));

function renderBlock() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ForemanNewPhones />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('ForemanNewPhones', () => {
    it('draws nothing when none of his people is asking', async () => {
        vi.mocked(foremanApi.getDeviceRequests).mockResolvedValue([]);
        const { container } = renderBlock();
        await waitFor(() => expect(foremanApi.getDeviceRequests).toHaveBeenCalled());
        expect(container).toBeEmptyDOMElement();
    });

    it('a failed read does not take over the shift screen', async () => {
        vi.mocked(foremanApi.getDeviceRequests).mockRejectedValue(new TypeError('Failed to fetch'));
        const { container } = renderBlock();
        await waitFor(() => expect(foremanApi.getDeviceRequests).toHaveBeenCalled());
        expect(container).toBeEmptyDOMElement();
    });

    it("answers through the foreman's own route", async () => {
        vi.mocked(foremanApi.getDeviceRequests).mockResolvedValue([
            {
                request_id: 'req-3',
                worker_id: 7,
                worker_name: 'Коваль Ірина',
                spec_order: 5,
                label: 'Android · Chrome',
                place: 'стіл A-1',
                asked_at: '2026-11-02T08:00:00+02:00',
            },
        ]);
        vi.mocked(foremanApi.answerDeviceRequest).mockResolvedValue({
            status: 'success',
            result: 'trusted',
            replaced: 1,
        });
        renderBlock();
        const user = userEvent.setup();
        expect(
            await screen.findByText('Нові телефони: Коваль Ірина — Android · Chrome, стіл A-1'),
        ).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Це він/вона' }));
        await user.click(screen.getByRole('button', { name: 'Замінити телефон' }));
        await waitFor(() =>
            expect(foremanApi.answerDeviceRequest).toHaveBeenCalledWith('req-3', 'replace'),
        );
    });
});
