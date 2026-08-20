// src/features/auth/hooks/useWorkerAuth.ts
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLoginMutation } from '@/features/auth/api/useAuthMutations.ts';
import { useSessionQuery } from '../api/authQueries';
import { useAuthStore } from '@/store/useAuthStore';
import { useToast } from '@/components/ui';
import { ApiError } from '@/api/client';
import { MANAGEMENT_DOOR_MARKER } from '@/features/auth/serverMarkers';

/**
 * What actually went wrong, in the words of the thing that broke.
 *
 * The error screen used to say «QR-код застарів» whatever happened — and
 * /auth/check is the one route that cannot fail because of a QR code: a dead
 * session id is simply not honoured and the answer is still 200. So that
 * sentence was wrong every single time it appeared. A dropped Wi-Fi, a backend
 * restarting mid-deploy, or a 429 shared with the whole plant through the NAT
 * hairpin were all reported to the worker as «go and scan the code again»,
 * which is the one thing that could not possibly help.
 */
function describeSessionFailure(error: unknown): string {
    if (error instanceof ApiError) {
        if (error.status === 429) return 'Забагато запитів. Зачекайте хвилину і спробуйте ще раз.';
        if (error.status >= 500) return 'Сервер тимчасово не відповідає. Спробуйте ще раз.';
        return error.message || 'Сервер відповів помилкою.';
    }
    return "Немає зв'язку із сервером. Перевірте Wi-Fi і спробуйте ще раз.";
}

interface WorkerAuthOptions {
    /**
     * The account exists but signs in through the other door: it holds a
     * management role, so the server refuses a QR login for it.
     *
     * A callback rather than a flag on the return value because the only
     * sensible response is a screen change, and the screen belongs to the
     * caller. Handed the person's own words back: the promotion that put them
     * here happened while they were signed out, and «спробуйте ще раз» is what
     * a QR-only screen would otherwise have told them for ever.
     */
    onManagementAccount?: () => void;
}

export function useWorkerAuth(sessionId: string | null, options: WorkerAuthOptions = {}) {
    const toast = useToast();
    const setAuthData = useAuthStore((state) => state.setAuthData);
    const clearAuth = useAuthStore((state) => state.clearAuth);
    const { workerCode, workerName, role } = useAuthStore();

    // Asked with a scanned QR code and without one. Without one the server
    // answers from the cookie, which is what identifies a phone opened from its
    // home-screen icon — and what clears the store when that cookie has died.
    // This one query also settles the demoted-director case that used to need a
    // second, separate check: a role change bumps token_version, the cookie
    // stops matching, and the answer comes back «not_authorized».
    const {
        data: sessionData,
        isLoading: isCheckingSession,
        isError: isSessionError,
        error: sessionError,
        refetch: recheckSession,
    } = useSessionQuery(sessionId);

    /**
     * A QR session the server has already refused.
     *
     * The id stays in the address bar after a failed attempt, so a reload — the
     * obvious thing to try — sends the same dead id and earns the same refusal,
     * for ever. It is recorded here and struck out of the URL, so the screen can
     * ask for a fresh scan instead of redrawing a form that cannot succeed.
     */
    const [qrRejected, setQrRejected] = useState(false);

    const forgetQrSession = useCallback(() => {
        setQrRejected(true);

        const url = new URL(window.location.href);
        if (!url.searchParams.has('session')) return;
        url.searchParams.delete('session');
        // replaceState, not a navigation: the person keeps their place, and the
        // dead id does not survive into the back stack either.
        window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
    }, []);

    useEffect(() => {
        if (sessionData?.status === 'success') {
            setAuthData({
                workerCode: sessionData.worker_id ?? null,
                workerName: sessionData.worker_name ?? null,
                role: sessionData.role ?? null,
                hasTg: sessionData.has_tg ?? false,
            });
        } else if (sessionData?.status === 'not_authorized') {
            // The server has already cleared the expired cookie. Without doing the same here,
            // the leftover in localStorage shows the cabinet for a session that no longer exists.
            clearAuth();
        }
    }, [sessionData, setAuthData, clearAuth]);

    const loginMutation = useLoginMutation();

    // Read through a ref so the handler below stays stable: the caller passes
    // an inline arrow, and depending on it would rebuild the handler on every
    // render of the screen that owns it.
    const onManagementAccountRef = useRef(options.onManagementAccount);
    useEffect(() => {
        onManagementAccountRef.current = options.onManagementAccount;
    }, [options.onManagementAccount]);

    // 401 from these two routes means one thing only: the QR session is gone.
    // A toast alone left the person on a form still wired to the dead id.
    const handleAuthError = useCallback(
        (error: Error) => {
            if (error instanceof ApiError && error.status === 401) forgetQrSession();
            // 403 with this sentence is not a failure to sign in — it is the
            // right person at the wrong door, which is what a promotion does
            // to somebody who was a worker yesterday. Send them through it
            // instead of printing directions and leaving them on this form.
            if (
                error instanceof ApiError &&
                error.status === 403 &&
                error.message.includes(MANAGEMENT_DOOR_MARKER)
            ) {
                onManagementAccountRef.current?.();
                return;
            }
            toast.error(error.message || 'Сервер не відповідає', 6000);
        },
        [forgetQrSession, toast],
    );

    const login = (contact_info: string) => {
        loginMutation.mutate(
            { session_id: sessionId || '', contact_info },
            {
                onSuccess: (data) => {
                    if (data.status === 'success') {
                        setAuthData({
                            workerCode: data.worker_id ?? null,
                            workerName: data.worker_name ?? null,
                            role: data.role ?? null,
                            hasTg: data.has_tg ?? false,
                        });
                    } else {
                        toast.error(data.detail || data.message || 'Співробітника не знайдено');
                    }
                },
                // alert() blocked the whole application until "OK" was pressed and could
                // be neither styled nor driven from the keyboard. Toasts now.
                onError: handleAuthError,
            },
        );
    };

    let status: 'checking' | 'needs_interaction' | 'success' | 'error' = 'checking';

    if (isCheckingSession) {
        status = 'checking';
    } else if (isSessionError || sessionData?.status === 'error') {
        status = 'error';
    } else if (workerCode && workerName) {
        status = 'success';
    } else {
        status = 'needs_interaction';
    }

    return {
        status,
        message: isSessionError
            ? describeSessionFailure(sessionError)
            : sessionData?.detail || sessionData?.message || '',
        /**
         * Whether the failure above is one that trying again can fix. Every one
         * of them is: /auth/check breaks on the connection, not on the code.
         */
        canRetry: isSessionError,
        retryCheck: () => void recheckSession(),
        workerNumber: workerCode || '',
        workerName: workerName || '',
        role: role || '',
        /**
         * Whether this browser holds a QR session the server might still honour.
         * Without one the login form is pointless — every submit ends in the
         * same 401 — so the screen asks for a scan instead.
         */
        hasQrSession: Boolean(sessionId) && !qrRejected,
        isSubmitting: loginMutation.isPending,
        login,
    };
}
