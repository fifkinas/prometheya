// src/features/auth/hooks/useLogout.ts
import { useCallback, useEffect } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import { useAuthStore } from '@/store/useAuthStore';
import { useConfirm, type ConfirmOptions } from '@/components/ui';

const DEFAULT_PROMPT: ConfirmOptions = {
    title: 'Вийти з профілю?',
    message: 'Доступ до панелі буде закрито — щоб повернутися, треба увійти знову.',
    confirmLabel: 'Вийти',
    danger: true,
};

/**
 * Everything leaving does to THIS browser, with no server call in it.
 *
 * Split out because signing out is no longer the only way a session ends here:
 * «Пристрої» lets a person end the very device they are reading the list on,
 * and the server has already cleared the cookie in that same response. Calling
 * `/auth/logout` afterwards would be asking the server to end a session that
 * no longer exists — but the local half has to happen all the same, and it is
 * the half that is easy to get wrong.
 *
 * The cache matters as much as the cookie: it holds the last person's
 * surnames, rates and attendance, and on a shared wall tablet the next person
 * to sign in would be handed them.
 *
 * `notice` is one sentence for the login screen, when this browser is leaving
 * because of something the person just did and would otherwise not be told
 * («СК-40»): `useLeaveNotice` reads it there.
 */
export function useLeaveSession() {
    const navigate = useNavigate();
    const queryClient = useQueryClient();
    const clearAuth = useAuthStore((state) => state.clearAuth);

    return useCallback(
        (notice?: string) => {
            clearAuth();
            // Navigate before clearing the cache: the screens below are all gated
            // on data this throws away, and clearing first would flash their
            // «не вдалося завантажити» state on the way out.
            void navigate('/', { replace: true, state: notice ? { notice } : null });
            queryClient.clear();
        },
        [clearAuth, navigate, queryClient],
    );
}

/**
 * The sentence `useLeaveSession` carried here, for as long as this location lasts.
 *
 * Read off the location rather than copied into a state, so the next navigation
 * takes it away by itself: the login screen of the next sign-out in this same
 * mounted screen shows nothing old. The browser's own copy goes as soon as it is
 * read, or a reload would say it again. That is `replaceState` and not a navigate:
 * a navigate would take the sentence away before anybody had read it. `usr` is
 * where React Router keeps its state in `history.state`.
 */
export function useLeaveNotice(): string | null {
    const location = useLocation();
    const carried = (location.state as { notice?: unknown } | null)?.notice;
    const notice = typeof carried === 'string' ? carried : null;

    useEffect(() => {
        if (notice === null) return;
        window.history.replaceState({ ...(window.history.state as object), usr: null }, '');
    }, [notice]);

    return notice;
}

/**
 * The one way out of the application.
 *
 * It has to do four things, and three screens did only one of them: the control
 * panel, the HR calendar and the warehouse called `clearAuth()` and nothing
 * else. That empties localStorage — while the `worker_code` cookie stays alive
 * on the server, `useManagementSession` re-reads it, still answers «доступ є»,
 * and none of the three navigate anywhere. Nothing changed on screen at all,
 * which is exactly how the owner described it: «в пустоту нажимать её или нет»
 * (19.08.2026).
 *
 * So: ask, kill the cookie, then everything `useLeaveSession` does above.
 *
 * The server call is wrapped: a network blip must not be able to keep somebody
 * signed in. If `/auth/logout` never answers, the local half still happens and
 * the browser still leaves — the cookie then dies of its own 12-hour expiry.
 */
export function useLogout() {
    const confirm = useConfirm();
    const leave = useLeaveSession();

    return useCallback(
        async (prompt?: ConfirmOptions): Promise<boolean> => {
            const ok = await confirm(prompt ?? DEFAULT_PROMPT);
            if (!ok) return false;

            try {
                await authApi.logout();
            } catch {
                // The server never answered. Nothing can be done about the
                // cookie from here — it dies of its own 12-hour expiry — and a
                // network blip must not be able to keep somebody signed in.
            }

            leave();
            return true;
        },
        [confirm, leave],
    );
}
