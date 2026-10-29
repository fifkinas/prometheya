import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import ColorField from './ColorField';
import { batteryColorsApi } from '@/api/batteryColors.api';
import type { BatteryConfig } from '@/api/director.api';

vi.mock('@/api/batteryColors.api', () => ({
    batteryColorsApi: {
        groups: vi.fn(),
        createGroup: vi.fn(),
        updateGroup: vi.fn(),
        deleteGroup: vi.fn(),
        setCardColor: vi.fn(),
    },
}));

const CARD = {
    id: 14,
    name: 'PRO-6S3P-21700-EVE50E-02',
    revision: 2,
    color: { bg: '#3f3f46', fg: '#ffffff' },
    color_group: { id: 1, name: 'EVE' },
    color_override: null,
} as BatteryConfig;

function renderField() {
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
    return render(<ColorField card={CARD} canManage />, { wrapper });
}

/** The pill at the top of the field, the battery as every picker draws it. */
const preview = () => screen.getAllByTestId('battery-pill')[0]!;

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(batteryColorsApi.groups).mockResolvedValue([
        { id: 1, name: 'EVE', color: '#52525b', cards: [] },
        { id: 2, name: 'Samsung', color: '#226e36', cards: [] },
    ]);
});

describe('ColorField', () => {
    it('previews the group colour one shade deeper for revision 02', async () => {
        renderField();

        await screen.findByRole('radio', { name: 'EVE' });
        // #52525b at lightness −0.08 is the shade the server sends for rev. 02.
        await waitFor(() => expect(preview()).toHaveStyle({ backgroundColor: '#3f3f46' }));
        expect(screen.getByRole('radio', { name: 'EVE' })).toHaveAttribute('aria-checked', 'true');
    });

    it('previews a typed own colour before it is saved', async () => {
        const user = userEvent.setup();
        renderField();
        await screen.findByRole('radio', { name: 'EVE' });

        await user.type(screen.getByLabelText('Свій колір'), '#f0b54a');

        expect(preview()).toHaveStyle({ backgroundColor: '#f0b54a', color: '#111111' });
        expect(screen.getByRole('button', { name: 'Зберегти свій колір' })).toBeInTheDocument();
        expect(batteryColorsApi.setCardColor).not.toHaveBeenCalled();
    });

    it('saves the group picked at once, keeping the own colour as it is', async () => {
        const user = userEvent.setup();
        vi.mocked(batteryColorsApi.setCardColor).mockResolvedValue({
            id: 14,
            color: { bg: '#184f27', fg: '#ffffff' },
            color_group: { id: 2, name: 'Samsung' },
            color_override: null,
        });
        renderField();

        await user.click(await screen.findByRole('radio', { name: 'Samsung' }));

        await waitFor(() =>
            expect(batteryColorsApi.setCardColor).toHaveBeenCalledWith(14, {
                color_group_id: 2,
                color_override: null,
            }),
        );
        expect(
            await screen.findByText('«PRO-6S3P-21700-EVE50E-02»: група «Samsung»'),
        ).toBeInTheDocument();
    });

    it('refuses a malformed own colour in Ukrainian', async () => {
        const user = userEvent.setup();
        renderField();
        await screen.findByRole('radio', { name: 'EVE' });

        await user.type(screen.getByLabelText('Свій колір'), 'abc');

        expect(screen.getByText('Свій колір задається як #rrggbb')).toBeInTheDocument();
    });
});
