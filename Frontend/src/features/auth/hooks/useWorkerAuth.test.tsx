import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, screen, waitFor } from '@testing-library/react';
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

describe('useWorkerAuth when nobody holds the number («СК-55», E4)', () => {
    const SENTENCE =
        'Сайт не знайшов цей номер. Перевірте цифри. Якщо все правильно - зверніться до бригадира або у відділ кадрів.';

    it('keeps the code and holds the sentence until the number changes', async () => {
        window.history.replaceState(null, '', '/?session=alive');
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });
        vi.mocked(authApi.login).mockRejectedValue(new ApiError(404, { detail: SENTENCE }));

        const { result } = renderAuth('alive');
        await waitFor(() => expect(result.current.status).toBe('needs_interaction'));

        act(() => result.current.login('0501112233'));

        await waitFor(() => expect(result.current.numberRefusal).toBe(SENTENCE));
        // Not a toast that vanishes, and not the code's refusal.
        expect(screen.queryByText(SENTENCE)).not.toBeInTheDocument();
        expect(result.current.qrRefusal).toBeNull();
        expect(result.current.hasQrSession).toBe(true);
        expect(window.location.search).toBe('?session=alive');

        act(() => result.current.clearNumberRefusal());
        expect(result.current.numberRefusal).toBeNull();
    });
});

/**
 * The code somebody else scanned days ago, still sitting in the address bar.
 *
 * A QR id outlives its minute in history, in a bookmark and on a home screen.
 * The next person to open that browser — a shared laptop in the office — got a
 * login form wired to the dead id: they typed their own phone number, pressed
 * «Продовжити», and were answered with «QR-код недійсний або застарів» for
 * something they had never done (owner, 26.08.2026: «падает с ошибкой сбоку»).
 * /auth/check now says whether the id is still worth anything, and that answer
 * arrives before anybody has typed a digit.
 */
describe('useWorkerAuth when /auth/check reports on the code itself', () => {
    it('drops a dead code before the next person types anything', async () => {
        window.history.replaceState(null, '', '/?session=long-gone');
        vi.mocked(authApi.checkSession).mockResolvedValue({
            status: 'not_authorized',
            qr_valid: false,
        });

        const { result } = renderAuth('long-gone');

        await waitFor(() => expect(result.current.hasQrSession).toBe(false));
        expect(window.location.search).toBe('');
        // The whole point: nothing was attempted, so nothing was refused, so
        // there is no red sentence beside the field about somebody else's scan.
        expect(authApi.login).not.toHaveBeenCalled();
        expect(screen.queryByText(/QR/)).not.toBeInTheDocument();
    });

    it('keeps a code the tablet is still showing', async () => {
        window.history.replaceState(null, '', '/?session=alive');
        vi.mocked(authApi.checkSession).mockResolvedValue({
            status: 'not_authorized',
            qr_valid: true,
        });

        const { result } = renderAuth('alive');

        await waitFor(() => expect(result.current.status).toBe('needs_interaction'));
        expect(result.current.hasQrSession).toBe(true);
        expect(window.location.search).toBe('?session=alive');
    });

    it('treats silence as «the server did not say», never as a refusal', async () => {
        // A phone running yesterday's bundle, or a browser that reached an
        // older backend mid-deploy. Throwing the scan away on a missing field
        // would cost a fresh walk to the tablet for nothing.
        window.history.replaceState(null, '', '/?session=alive');
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });

        const { result } = renderAuth('alive');

        await waitFor(() => expect(result.current.status).toBe('needs_interaction'));
        expect(result.current.hasQrSession).toBe(true);
        expect(window.location.search).toBe('?session=alive');
    });
});

/**
 * «Вхід через QR недоступний» — the far side of a promotion.
 *
 * A callback used to live here that turned this one 403 into a screen change,
 * because the sentence it carried named a button and the form the person was
 * standing on could never succeed. The login screen asks /auth/identify before
 * it asks for anything now, so a management contact never reaches /auth/login
 * — and the refusal, if anything ever does reach it, is a sentence a person
 * can act on. It is shown, not swallowed.
 */
describe('useWorkerAuth when the account has been promoted', () => {
    it('shows the refusal and keeps the scanned code', async () => {
        window.history.replaceState(null, '', '/?session=alive');
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });
        vi.mocked(authApi.login).mockRejectedValue(
            new ApiError(403, {
                detail:
                    'Для цього облікового запису вхід через QR недоступний. ' +
                    'Введіть номер телефону на сторінці входу — система запитає пароль.',
            }),
        );

        const { result } = renderAuth('alive');
        await waitFor(() => expect(result.current.status).toBe('needs_interaction'));

        act(() => result.current.login('0501112233'));

        expect(await screen.findByText(/система запитає пароль/)).toBeInTheDocument();
        // The QR session is untouched: it was never the thing that was wrong,
        // and striking it out would cost the person a fresh scan for nothing.
        expect(result.current.hasQrSession).toBe(true);
    });

    it('says what went wrong for every other refusal too', async () => {
        window.history.replaceState(null, '', '/?session=alive');
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });
        vi.mocked(authApi.login).mockRejectedValue(
            new ApiError(403, { detail: 'Вхід дозволено лише з мережі заводу' }),
        );

        const { result } = renderAuth('alive');
        await waitFor(() => expect(result.current.status).toBe('needs_interaction'));

        act(() => result.current.login('0501112233'));

        expect(await screen.findByText(/лише з мережі заводу/)).toBeInTheDocument();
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

    /**
     * The 24.08.2026 outage, pinned so it cannot come back silently.
     *
     * The server had taken a new DHCP lease while the router went on
     * forwarding 80/443 to the address it used to hold, so requests fell into
     * a black hole instead of being refused — and TCP answers that slowly.
     * Before api/client.ts grew a deadline the promise never settled at all,
     * this hook stayed on 'checking' and the plant spent the morning watching
     * «Перевіряємо сесію» spin. The point of this test is not which sentence
     * appears: it is that an unanswered request now ENDS.
     */
    it('reaches the error screen when the server never answers at all', async () => {
        vi.mocked(authApi.checkSession).mockRejectedValue(
            new Error("Сервер не відповідає. Перевірте зв'язок і спробуйте ще раз."),
        );

        const { result } = renderAuth(null);

        await waitFor(() => expect(result.current.status).toBe('error'));
        // canRetry is what draws «Спробувати ще раз», which refetches in place
        // rather than reloading — a reload would throw away a scanned code.
        expect(result.current.canRetry).toBe(true);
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

describe('useWorkerAuth on a phone the person has not been confirmed on («СК-30»)', () => {
    const CONFIRM = {
        status: 'confirm_device',
        via: 'telegram' as const,
        request_id: 'req-1',
        title: 'Новий телефон — потрібне підтвердження',
        line: 'Підтвердіть у Telegram: бот надіслав вам запит.',
    };

    async function waiting() {
        window.history.replaceState(null, '', '/?session=alive');
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });
        vi.mocked(authApi.login).mockResolvedValue(CONFIRM);
        const view = renderAuth('alive');
        await waitFor(() => expect(view.result.current.status).toBe('needs_interaction'));
        act(() => view.result.current.login('0501112233'));
        await waitFor(() => expect(view.result.current.newPhone).not.toBeNull());
        return view;
    }

    it('waits instead of signing in, and says nothing as if it had failed', async () => {
        const { result } = await waiting();

        expect(result.current.newPhone).toEqual({
            requestId: 'req-1',
            title: CONFIRM.title,
            line: CONFIRM.line,
        });
        expect(result.current.status).toBe('needs_interaction');
        expect(useAuthStore.getState().workerName).toBeFalsy();
        expect(screen.queryByText('Співробітника не знайдено')).toBeNull();
        expect(window.location.search).toBe('?session=alive');
    });

    it("the poll's success is the login, with the table's seat", async () => {
        const { result } = await waiting();

        act(() =>
            result.current.finishNewPhone({
                status: 'success',
                worker_id: '1042',
                worker_pk: 7,
                worker_name: 'Коваль Ірина',
                role: 'worker',
                seat: { result: 'seated' } as never,
            }),
        );

        await waitFor(() => expect(result.current.status).toBe('success'));
        expect(result.current.newPhone).toBeNull();
        expect(result.current.workerName).toBe('Коваль Ірина');
        expect(result.current.seat).toEqual({ result: 'seated' });
    });

    it('leaving after a refusal keeps the code, leaving after «scan again» drops it', async () => {
        const { result } = await waiting();

        act(() => result.current.leaveNewPhone(false));
        expect(result.current.newPhone).toBeNull();
        expect(result.current.hasQrSession).toBe(true);

        act(() => result.current.login('0501112233'));
        await waitFor(() => expect(result.current.newPhone).not.toBeNull());
        act(() => result.current.leaveNewPhone(true));
        expect(result.current.hasQrSession).toBe(false);
        expect(window.location.search).toBe('');
    });

    it.each([
        [429, 'Забагато запитів на новий телефон — спробуйте за 10 хвилин'],
        [503, 'Підтвердження нового телефону зараз недоступне — спробуйте за хвилину'],
    ])("keeps a %i's sentence on screen and the code alive", async (status, detail) => {
        window.history.replaceState(null, '', '/?session=alive');
        vi.mocked(authApi.checkSession).mockResolvedValue({ status: 'not_authorized' });
        vi.mocked(authApi.login).mockRejectedValue(new ApiError(status, { detail }));
        const { result } = renderAuth('alive');
        await waitFor(() => expect(result.current.status).toBe('needs_interaction'));

        act(() => result.current.login('0501112233'));

        await waitFor(() => expect(result.current.qrRefusal).toBe(detail));
        expect(result.current.hasQrSession).toBe(true);
        expect(window.location.search).toBe('?session=alive');
    });
});
