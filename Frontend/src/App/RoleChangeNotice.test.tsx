import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { foremanApi } from '@/api/foreman.api';
import { viewAsApi } from '@/api/viewAs.api';
import { useAuthStore } from '@/store/useAuthStore';
import { RoleChangeNotice } from './RoleChangeNotice';

vi.mock('@/api/authService', () => ({
    authApi: { getRoleNotice: vi.fn(), ackRoleNotice: vi.fn() },
}));
vi.mock('@/api/foreman.api', () => ({
    foremanApi: { checkSession: vi.fn() },
}));
vi.mock('@/api/viewAs.api', () => ({
    viewAsApi: { current: vi.fn(), enter: vi.fn(), leave: vi.fn() },
}));

const PROMOTION = {
    from: 'worker',
    from_label: 'Працівник',
    to: 'hr',
    to_label: 'HR-Менеджер',
    at: '2026-08-19T14:30:00+03:00',
};

function renderNotice(route = '/') {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <MemoryRouter initialEntries={[route]}>{children}</MemoryRouter>
        </QueryClientProvider>
    );
    return render(<RoleChangeNotice />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    // Somebody is signed in — the notice is not asked for otherwise.
    useAuthStore.setState({ workerCode: 'W-007', workerName: 'Тестовий', role: 'hr' });
    vi.mocked(foremanApi.checkSession).mockResolvedValue({ status: 'error', detail: 'Немає' });
    // Nobody is wearing anybody else's screen unless a test says so.
    vi.mocked(viewAsApi.current).mockResolvedValue(null);
});

/**
 * A role change bumps token_version, which retires the person's cookie on the
 * spot — so there is no session left for a toast to be drawn in. The server
 * stamps the old role onto the worker row and this reads it back when there is
 * finally somebody to tell.
 */
describe('RoleChangeNotice', () => {
    it('renders nothing when nothing happened, which is the usual case', async () => {
        vi.mocked(authApi.getRoleNotice).mockResolvedValue(null);
        renderNotice();

        await waitFor(() => {
            expect(authApi.getRoleNotice).toHaveBeenCalled();
        });
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('names both ends of the change', async () => {
        vi.mocked(authApi.getRoleNotice).mockResolvedValue(PROMOTION);
        renderNotice();

        expect(await screen.findByText('Вашу роль змінено')).toBeInTheDocument();
        expect(screen.getByText('Працівник')).toBeInTheDocument();
        expect(screen.getByText('HR-Менеджер')).toBeInTheDocument();
    });

    it('disappears for good once it has been read', async () => {
        vi.mocked(authApi.getRoleNotice).mockResolvedValue(PROMOTION);
        vi.mocked(authApi.ackRoleNotice).mockResolvedValue({ status: 'success' });
        renderNotice();

        await screen.findByText('Вашу роль змінено');
        await userEvent.click(screen.getByRole('button', { name: 'Зрозуміло' }));

        await waitFor(() => {
            expect(authApi.ackRoleNotice).toHaveBeenCalled();
        });
        await waitFor(() => {
            expect(screen.queryByText('Вашу роль змінено')).not.toBeInTheDocument();
        });
    });

    it('closes even when the acknowledgement fails', async () => {
        // A failed ack means the notice returns at the next login, which is a
        // repetition. Refusing to close would be a trapped screen.
        vi.mocked(authApi.getRoleNotice).mockResolvedValue(PROMOTION);
        vi.mocked(authApi.ackRoleNotice).mockRejectedValue(new Error('мережа впала'));
        renderNotice();

        await screen.findByText('Вашу роль змінено');
        await userEvent.click(screen.getByRole('button', { name: 'Зрозуміло' }));

        await waitFor(() => {
            expect(screen.queryByText('Вашу роль змінено')).not.toBeInTheDocument();
        });
    });

    it('says nothing about a role while the screen belongs to somebody else', async () => {
        // «К-N15»: the notice route is a GET, so in the mode it answers about
        // the TARGET. «Вашу роль змінено» would be a false statement about the
        // reader's own account — and its acknowledgement is a POST the mode
        // refuses anyway.
        vi.mocked(viewAsApi.current).mockResolvedValue({
            name: 'Іваненко Іван',
            code: 'T4821',
            expires_at: '2026-09-12T11:35:00+03:00',
        });
        vi.mocked(authApi.getRoleNotice).mockResolvedValue(PROMOTION);
        renderNotice();

        await waitFor(() => {
            expect(viewAsApi.current).toHaveBeenCalled();
        });
        expect(authApi.getRoleNotice).not.toHaveBeenCalled();
        expect(screen.queryByText('Вашу роль змінено')).not.toBeInTheDocument();
    });

    it('says nothing on the wall tablet or the shop-floor display', async () => {
        vi.mocked(authApi.getRoleNotice).mockResolvedValue(PROMOTION);
        renderNotice('/tablet');

        await waitFor(() => {
            expect(foremanApi.checkSession).not.toHaveBeenCalled();
        });
        expect(authApi.getRoleNotice).not.toHaveBeenCalled();
        expect(screen.queryByText('Вашу роль змінено')).not.toBeInTheDocument();
    });
});
