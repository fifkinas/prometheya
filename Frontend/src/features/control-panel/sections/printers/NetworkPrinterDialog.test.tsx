import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import NetworkPrinterDialog from './NetworkPrinterDialog';
import { ApiError } from '@/api/client';
import { staffApi } from '@/api/staff.api';
import { cardRepair, cardState } from '../devices/words';

/**
 * «Додати мережевий принтер» («Т-3», 03.10.2026).
 *
 * Three fields and the server's sentence: the address is read off the
 * printer's self-test page, so the one thing that goes wrong is an address
 * outside the plant's network — and the server names the ranges. That sentence
 * has to land in the dialog, beside the field, not in a toast that fades.
 */

vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return { ...actual, staffApi: { createNetworkPrinter: vi.fn() } };
});

function renderDialog(onAdded = vi.fn()) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    render(<NetworkPrinterDialog isOpen onClose={vi.fn()} onAdded={onAdded} />, { wrapper });
    return onAdded;
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('NetworkPrinterDialog', () => {
    it('sends the trimmed address with the roll and names the card after the address', async () => {
        vi.mocked(staffApi.createNetworkPrinter).mockResolvedValue({ status: 'success' });
        const onAdded = renderDialog();

        await userEvent.type(screen.getByLabelText('Адреса в мережі'), ' 192.168.0.60 ');
        await userEvent.click(screen.getByRole('button', { name: 'Додати принтер' }));

        await waitFor(() => expect(onAdded).toHaveBeenCalledWith('Мережевий принтер 192.168.0.60'));
        expect(staffApi.createNetworkPrinter).toHaveBeenCalledWith({
            label_uk: '',
            address: '192.168.0.60',
            roll: '30x20',
        });
    });

    it('cannot be pressed with no address', () => {
        renderDialog();
        expect(screen.getByRole('button', { name: 'Додати принтер' })).toBeDisabled();
    });

    it("shows the server's refusal in place, and clears it when the address changes", async () => {
        const sentence =
            'Адреса принтера має бути IPv4-адресою в мережі заводу (192.168.0.0/24) — тією, яку роутер закріпив за принтером. Її видно на самотесті принтера.';
        vi.mocked(staffApi.createNetworkPrinter).mockRejectedValue(
            new ApiError(400, { detail: sentence }),
        );
        const onAdded = renderDialog();

        await userEvent.type(screen.getByLabelText('Адреса в мережі'), '8.8.8.8');
        await userEvent.click(screen.getByRole('button', { name: 'Додати принтер' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
        expect(onAdded).not.toHaveBeenCalled();

        await userEvent.type(screen.getByLabelText('Адреса в мережі'), '1');
        expect(screen.queryByRole('alert')).toBeNull();
    });
});

describe('the network states on «Пристрої»', () => {
    it('reads a printer that answered as in the network and a silent one as a danger', () => {
        expect(cardState('network')).toEqual({ text: 'у мережі', tone: 'success' });
        expect(cardState('unreachable')).toEqual({
            text: 'не відповідає в мережі',
            tone: 'danger',
        });
        expect(cardRepair('unreachable')).toContain('Ethernet');
        expect(cardRepair('network')).toBeNull();
    });
});
