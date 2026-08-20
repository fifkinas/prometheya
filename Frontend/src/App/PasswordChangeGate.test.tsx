import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { foremanApi } from '@/api/foreman.api';
import { ToastProvider } from '@/components/ui';
import { PasswordChangeGate } from './PasswordChangeGate';

vi.mock('@/api/foreman.api', () => ({
    foremanApi: { checkSession: vi.fn(), changePin: vi.fn() },
}));

/** `/foreman/check-session` as it answers a signed-in manager. */
function session(over: Record<string, unknown> = {}) {
    return {
        status: 'success',
        worker_id: 'D-001',
        full_name: 'Тестовий Керівник',
        role: 'hr',
        permissions: [],
        must_change_password: false,
        ...over,
    };
}

function renderGate(route = '/hr-dashboard') {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <MemoryRouter initialEntries={[route]}>{children}</MemoryRouter>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<PasswordChangeGate />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
});

/**
 * A password issued by a director is spoken out loud and known to two people.
 * That is acceptable for exactly one login, which is what this gate enforces.
 */
describe('PasswordChangeGate', () => {
    it('renders nothing for somebody whose password is their own', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session());
        renderGate();

        await waitFor(() => {
            expect(foremanApi.checkSession).toHaveBeenCalled();
        });
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('covers the panel while a director-issued password is still in force', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(
            session({ must_change_password: true }),
        );
        renderGate();

        expect(
            await screen.findByRole('alertdialog', { name: 'Придумайте свій пароль' }),
        ).toBeInTheDocument();
    });

    it('lifts once the person has replaced it', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(
            session({ must_change_password: true }),
        );
        vi.mocked(foremanApi.changePin).mockResolvedValue({ status: 'success' });
        renderGate();

        await screen.findByRole('alertdialog', { name: 'Придумайте свій пароль' });
        await userEvent.type(screen.getByLabelText('Тимчасовий пароль'), '481902');
        await userEvent.type(screen.getByLabelText('Новий пароль'), 'своя-таємниця');
        await userEvent.type(screen.getByLabelText('Новий пароль ще раз'), 'своя-таємниця');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти пароль' }));

        await waitFor(() => {
            expect(foremanApi.changePin).toHaveBeenCalledWith('481902', 'своя-таємниця');
        });
        await waitFor(() => {
            expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
        });
    });

    it('refuses a mistyped repeat without asking the server', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(
            session({ must_change_password: true }),
        );
        renderGate();

        await screen.findByRole('alertdialog', { name: 'Придумайте свій пароль' });
        await userEvent.type(screen.getByLabelText('Тимчасовий пароль'), '481902');
        await userEvent.type(screen.getByLabelText('Новий пароль'), 'перший-варіант');
        await userEvent.type(screen.getByLabelText('Новий пароль ще раз'), 'другий-варіант');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти пароль' }));

        expect(await screen.findByText('Паролі не збігаються.')).toBeInTheDocument();
        expect(foremanApi.changePin).not.toHaveBeenCalled();
    });

    it('never asks the wall tablet or the shop-floor display anything', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(
            session({ must_change_password: true }),
        );
        // Nobody stands in front of these two, so a form that waits for typing
        // there is a stopped production line, not a security measure.
        renderGate('/tv');

        await waitFor(() => {
            expect(foremanApi.checkSession).not.toHaveBeenCalled();
        });
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });
});
