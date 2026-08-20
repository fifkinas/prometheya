import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { ToastProvider } from '@/components/ui';
import { authApi } from '@/api/authService';
import { useAuthStore } from '@/store/useAuthStore';
import { useWorkerAuth } from './useWorkerAuth';

/**
 * The phone's way in, and the loop it used to trap people in.
 *
 * A worker whose 12-hour session had expired opened the site the way they
 * always did — the home-screen icon, which loads `/` with no `?session=` —
 * and got a login form that could never succeed, because the QR check on the
 * server refuses an empty session id. These tests pin the two halves of the
 * fix: ask the server even without a code, and stop pretending a refused code
 * is still worth something (owner report, 19.08.2026).
 */
vi.mock('@/api/authService', () => ({
    authApi: { checkSession: vi.fn(), login: vi.fn() },
}));

function renderAuth(sessionId: string | null) {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return renderHook(() => useWorkerAuth(sessionId), { wrapper });
}

function renderAuthWithHandler(sessionId: string | null, onManagementAccount: () => void) {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return renderHook(() => useWorkerAuth(sessionId, { onManagementAccount }), { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    useAuthStore.getState().clearAuth();
    window.history.replaceState(null, '', '/');
});

describe('useWorkerAuth without a QR code', () => {
    it('still asks the server who the browser is', async () => {
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });

        renderAuth(null);

        await waitFor(() => expect(authApi.checkSession).toHaveBeenCalledWith(null));
    });

    it('signs in a worker whose cookie is still alive', async () => {
        vi.mocked(authApi.checkSession).mockResolvedValue({
            status: 'success',
            worker_id: '042',
            worker_name: 'Шевченко Іван',
            role: 'worker',
        });

        const { result } = renderAuth(null);

        await waitFor(() => expect(result.current.status).toBe('success'));
        expect(result.current.workerName).toBe('Шевченко Іван');
    });

    it('clears the stale cabinet left in local storage when the cookie is gone', async () => {
        useAuthStore.getState().setAuthData({ workerCode: '042', workerName: 'Хтось Давній' });
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });

        const { result } = renderAuth(null);

        await waitFor(() => expect(result.current.status).toBe('needs_interaction'));
        expect(useAuthStore.getState().workerCode).toBeNull();
        expect(result.current.hasQrSession).toBe(false);
    });
});

describe('useWorkerAuth with a QR code the server refuses', () => {
    it('stops offering the forms and strikes the dead id out of the address', async () => {
        window.history.replaceState(null, '', '/?session=long-gone');
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });
        vi.mocked(authApi.login).mockRejectedValue(
            new ApiError(401, { detail: 'QR-код недійсний або застарів.' }),
        );

        const { result } = renderAuth('long-gone');
        await waitFor(() => expect(result.current.status).toBe('needs_interaction'));
        expect(result.current.hasQrSession).toBe(true);

        act(() => result.current.login('0501112233'));

        await waitFor(() => expect(result.current.hasQrSession).toBe(false));
        // A reload is the obvious next thing a person tries; it must not send
        // the same refused id back and earn the same refusal.
        expect(window.location.search).toBe('');
    });

    it('keeps the code when the failure is not about the QR at all', async () => {
        window.history.replaceState(null, '', '/?session=alive');
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });
        vi.mocked(authApi.login).mockRejectedValue(
            new ApiError(500, { detail: 'Помилка сервера' }),
        );

        const { result } = renderAuth('alive');
        await waitFor(() => expect(result.current.status).toBe('needs_interaction'));

        act(() => result.current.login('0501112233'));

        await waitFor(() => expect(authApi.login).toHaveBeenCalled());
        expect(result.current.hasQrSession).toBe(true);
        expect(window.location.search).toBe('?session=alive');
    });
});

/**
 * «Ваш обліковий запис тепер керівний» — the far side of a promotion.
 *
 * Somebody promoted while signed out comes back to the QR screen they have
 * always used, types the phone number they have always typed, and the server
 * refuses: management has its own door. The refusal used to be a red sentence
 * on a form that could never succeed. It is now the door itself.
 */
describe('useWorkerAuth when the account has been promoted', () => {
    it('hands the caller the management door instead of a toast', async () => {
        window.history.replaceState(null, '', '/?session=alive');
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });
        vi.mocked(authApi.login).mockRejectedValue(
            new ApiError(403, {
                detail:
                    'Для цього облікового запису вхід через QR недоступний. ' +
                    'Скористайтеся кнопкою «Вхід для керівництва».',
            }),
        );
        const onManagementAccount = vi.fn();

        const { result } = renderAuthWithHandler('alive', onManagementAccount);
        await waitFor(() => expect(result.current.status).toBe('needs_interaction'));

        act(() => result.current.login('0501112233'));

        await waitFor(() => expect(onManagementAccount).toHaveBeenCalled());
        // The QR session is untouched: it was never the thing that was wrong,
        // and striking it out would cost the person a fresh scan for nothing.
        expect(result.current.hasQrSession).toBe(true);
    });

    it('leaves every other refusal alone', async () => {
        window.history.replaceState(null, '', '/?session=alive');
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });
        vi.mocked(authApi.login).mockRejectedValue(
            new ApiError(403, { detail: 'Вхід дозволено лише з мережі заводу' }),
        );
        const onManagementAccount = vi.fn();

        const { result } = renderAuthWithHandler('alive', onManagementAccount);
        await waitFor(() => expect(result.current.status).toBe('needs_interaction'));

        act(() => result.current.login('0501112233'));

        await waitFor(() => expect(authApi.login).toHaveBeenCalled());
        expect(onManagementAccount).not.toHaveBeenCalled();
    });
});

/**
 * /auth/check cannot fail because of a QR code — a dead session id is simply
 * not honoured and the answer is still 200. So «QR-код застарів» was the wrong
 * sentence every single time the error screen showed it: what actually broke
 * was the Wi-Fi, a backend restarting mid-deploy, or a 429 shared with the
 * whole plant through the NAT hairpin.
 */
describe('useWorkerAuth when the check itself fails', () => {
    it('blames the connection when there was no answer at all', async () => {
        vi.mocked(authApi.checkSession).mockRejectedValue(new Error('Network request failed'));

        const { result } = renderAuth(null);

        await waitFor(() => expect(result.current.status).toBe('error'));
        expect(result.current.message).toContain("Немає зв'язку із сервером");
        expect(result.current.canRetry).toBe(true);
    });

    it('says to wait when the plant has run the limit down', async () => {
        vi.mocked(authApi.checkSession).mockRejectedValue(
            new ApiError(429, { detail: 'Забагато спроб. Спробуйте пізніше.' }),
        );

        const { result } = renderAuth('alive');

        await waitFor(() => expect(result.current.status).toBe('error'));
        expect(result.current.message).toContain('Зачекайте хвилину');
    });

    it('never tells anybody to rescan a code that was never the problem', async () => {
        vi.mocked(authApi.checkSession).mockRejectedValue(new ApiError(503, { detail: '' }));

        const { result } = renderAuth('alive');

        await waitFor(() => expect(result.current.status).toBe('error'));
        expect(result.current.message).not.toContain('QR');
        // The scanned code survives the failure: it was never refused, so
        // striking it out would cost a walk back to the tablet for nothing.
        expect(result.current.hasQrSession).toBe(true);
    });
});

describe('useWorkerAuth has no way to register anybody', () => {
    it('exposes sign-in only', async () => {
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });

        const { result } = renderAuth('alive');

        await waitFor(() => expect(result.current.status).toBe('needs_interaction'));
        expect('register' in result.current).toBe(false);
    });
});
