import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import ColorsPanel from './ColorsPanel';
import { batteryColorsApi, type ColorGroup } from '@/api/batteryColors.api';

vi.mock('@/api/batteryColors.api', () => ({
    batteryColorsApi: {
        groups: vi.fn(),
        createGroup: vi.fn(),
        updateGroup: vi.fn(),
        deleteGroup: vi.fn(),
        setCardColor: vi.fn(),
    },
}));

const SAMSUNG: ColorGroup = {
    id: 1,
    name: 'Samsung',
    color: '#226e36',
    cards: [
        {
            id: 11,
            name: 'PRO-6S3P-21700-50S-01',
            revision: 1,
            is_active: true,
            color: { bg: '#226e36', fg: '#ffffff' },
        },
        {
            id: 12,
            name: 'PRO-6S3P-21700-50S-02',
            revision: 2,
            is_active: true,
            color: { bg: '#184f27', fg: '#ffffff' },
        },
    ],
};

function renderPanel({ canManage = true }: { canManage?: boolean } = {}) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<ColorsPanel canManage={canManage} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(batteryColorsApi.groups).mockResolvedValue([SAMSUNG]);
});

describe('ColorsPanel', () => {
    it('lists each group with its cards drawn in their shades', async () => {
        renderPanel();

        expect(await screen.findByDisplayValue('Samsung')).toBeInTheDocument();
        const pills = screen.getAllByTestId('battery-pill');
        expect(pills).toHaveLength(2);
        expect(pills[1]).toHaveStyle({ backgroundColor: '#184f27' });
    });

    it('creates a group from the name and the colour typed', async () => {
        const user = userEvent.setup();
        vi.mocked(batteryColorsApi.createGroup).mockResolvedValue({
            id: 2,
            name: 'Molicel',
            color: '#1f62a8',
            cards: [],
        });
        renderPanel();
        await screen.findByDisplayValue('Samsung');

        await user.type(screen.getByLabelText('Нова група'), 'Molicel');
        await user.click(screen.getByRole('button', { name: 'Додати групу' }));

        await waitFor(() =>
            expect(batteryColorsApi.createGroup).toHaveBeenCalledWith({
                name: 'Molicel',
                color: '#1f62a8',
            }),
        );
        expect(await screen.findByText('Групу «Molicel» додано: #1f62a8')).toBeInTheDocument();
    });

    it('names the card count before deleting, and deletes nothing on «Скасувати»', async () => {
        const user = userEvent.setup();
        renderPanel();
        await screen.findByDisplayValue('Samsung');

        await user.click(screen.getByRole('button', { name: 'Видалити групу «Samsung»' }));
        const dialog = await screen.findByRole('dialog');
        expect(
            within(dialog).getByText(/2 картки цієї групи стануть без кольору/),
        ).toBeInTheDocument();

        await user.click(within(dialog).getByRole('button', { name: 'Скасувати' }));
        expect(batteryColorsApi.deleteGroup).not.toHaveBeenCalled();
    });

    it('deletes the group once the confirmation is accepted', async () => {
        const user = userEvent.setup();
        vi.mocked(batteryColorsApi.deleteGroup).mockResolvedValue({
            id: 1,
            name: 'Samsung',
            cards: 2,
        });
        renderPanel();
        await screen.findByDisplayValue('Samsung');

        await user.click(screen.getByRole('button', { name: 'Видалити групу «Samsung»' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Видалити групу' }));

        await waitFor(() => expect(batteryColorsApi.deleteGroup).toHaveBeenCalledWith(1));
        expect(
            await screen.findByText('Групу «Samsung» видалено - 2 картки тепер без кольору'),
        ).toBeInTheDocument();
    });

    it('says the server refusal as it was given', async () => {
        const user = userEvent.setup();
        vi.mocked(batteryColorsApi.createGroup).mockRejectedValue(
            new Error('Колірна група з такою назвою вже є'),
        );
        renderPanel();
        await screen.findByDisplayValue('Samsung');

        await user.type(screen.getByLabelText('Нова група'), 'samsung');
        await user.click(screen.getByRole('button', { name: 'Додати групу' }));

        expect(await screen.findByText('Колірна група з такою назвою вже є')).toBeInTheDocument();
    });

    it('offers no writes without the right to manage', async () => {
        renderPanel({ canManage: false });
        await screen.findByDisplayValue('Samsung');

        expect(screen.queryByRole('button', { name: 'Додати групу' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Видалити/ })).not.toBeInTheDocument();
    });
});
