import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { BrowserRouter, MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useLeaveNotice, useLeaveSession, useLogout } from './useLogout';
import { authApi } from '@/api/authService';
import { useAuthStore } from '@/store/useAuthStore';
import { ConfirmProvider } from '@/components/ui';

vi.mock('@/api/authService', () => ({
    authApi: { logout: vi.fn() },
}));

const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
});

function Panel() {
    const logout = useLogout();
    return (
        <button type="button" onClick={() => void logout()}>
            Вийти
        </button>
    );
}

function renderPanel() {
    return render(
        <QueryClientProvider client={queryClient}>
            <ConfirmProvider>
                <MemoryRouter initialEntries={['/control-panel']}>
                    <Routes>
                        <Route path="/control-panel" element={<Panel />} />
                        <Route path="/" element={<div>login-page</div>} />
                    </Routes>
                </MemoryRouter>
            </ConfirmProvider>
        </QueryClientProvider>,
    );
}

/** The confirm dialog's own button — the page behind it carries «Вийти» too. */
async function confirmButton(name: string) {
    return within(await screen.findByRole('dialog')).getByRole('button', { name });
}

/** Click «Вийти» and agree to the confirmation that follows. */
async function signOut(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole('button', { name: 'Вийти' }));
    await user.click(await confirmButton('Вийти'));
}

describe('the sentence a browser leaves with («СК-40»)', () => {
    function Cabinet() {
        const leave = useLeaveSession();
        return (
            <button type="button" onClick={() => leave('Цей телефон забуто.')}>
                Забути
            </button>
        );
    }

    function Login() {
        return <p data-testid="said">{useLeaveNotice() ?? 'нічого'}</p>;
    }

    function renderApp() {
        return render(
            <QueryClientProvider client={queryClient}>
                <BrowserRouter>
                    <Routes>
                        <Route path="/cabinet" element={<Cabinet />} />
                        <Route path="/" element={<Login />} />
                    </Routes>
                </BrowserRouter>
            </QueryClientProvider>,
        );
    }

    it('reaches the login screen once: a reload does not say it again', async () => {
        window.history.pushState(null, '', '/cabinet');
        const user = userEvent.setup();
        const first = renderApp();

        await user.click(screen.getByRole('button', { name: 'Забути' }));
        expect(await screen.findByTestId('said')).toHaveTextContent('Цей телефон забуто.');
        await waitFor(() =>
            expect((window.history.state as { usr: unknown } | null)?.usr).toBeNull(),
        );
        expect(screen.getByTestId('said')).toHaveTextContent('Цей телефон забуто.');

        // A reload is a fresh router reading what the browser kept.
        first.unmount();
        renderApp();
        expect(screen.getByTestId('said')).toHaveTextContent('нічого');
    });
});

describe('useLogout', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(authApi.logout).mockResolvedValue({ status: 'success' });
        queryClient.clear();
        useAuthStore.getState().setAuthData({
            workerCode: '042',
            workerName: 'Тест Людина',
            role: 'super_admin',
            hasTg: true,
        });
    });

    it('keeps the session when the confirmation is declined', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(screen.getByRole('button', { name: 'Вийти' }));
        await user.click(await confirmButton('Скасувати'));

        expect(authApi.logout).not.toHaveBeenCalled();
        expect(useAuthStore.getState().workerCode).toBe('042');
    });

    // The defect this hook exists for: three screens cleared localStorage and
    // stopped there. The cookie outlived the click, the session check kept
    // answering «доступ є», and the page never moved.
    it('kills the cookie, the local session and the page in one go', async () => {
        const user = userEvent.setup();
        renderPanel();

        await signOut(user);

        await waitFor(() => expect(authApi.logout).toHaveBeenCalledTimes(1));
        expect(useAuthStore.getState().workerCode).toBeNull();
        expect(await screen.findByText('login-page')).toBeInTheDocument();
    });

    // A shared wall tablet: whatever the last person's queries cached —
    // surnames, rates, today's attendance — must not greet the next one.
    it('empties the query cache', async () => {
        const user = userEvent.setup();
        queryClient.setQueryData(['director', 'dashboard'], { workers: ['Тест Людина'] });
        renderPanel();

        await signOut(user);

        await waitFor(() =>
            expect(queryClient.getQueryData(['director', 'dashboard'])).toBeUndefined(),
        );
    });

    // A network blip must not be able to keep somebody signed in: the local
    // half happens either way, and the cookie then dies of its own expiry.
    it('leaves anyway when the server never answers', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.logout).mockRejectedValue(new Error('Network error'));
        renderPanel();

        await signOut(user);

        await waitFor(() => expect(useAuthStore.getState().workerCode).toBeNull());
        expect(await screen.findByText('login-page')).toBeInTheDocument();
    });
});
