// src/features/auth/hooks/useWorkerAuth.ts
import { useCallback, useEffect, useState } from 'react';
import { useLoginMutation } from '@/features/auth/api/useAuthMutations.ts';
import { useSessionQuery } from '../api/authQueries';
import { useAuthStore } from '@/store/useAuthStore';
import { useToast } from '@/components/ui';
import { ApiError } from '@/api/client';
import type { AuthResponse } from '@/api/authService';
import type { Seat } from '@/api/production.api';
import { describeSessionFailure } from '@/features/auth/sessionFailure';
import { NUMBER_NOT_FOUND, SCREEN_SHOWS_NO_CODE } from '@/features/auth/signInWords';

/** A login the server would not finish yet: this phone is new to this person («СК-30»). */
export interface NewPhoneWait {
    requestId: string;
    title: string;
    line: string;
}

// An `onManagementAccount` callback used to live here, watching /auth/login
// for the 403 that means «right person, wrong door» and switching the screen
// to the password form. The screen asks /auth/identify before it asks for
// anything, so that 403 is now unreachable from the login flow — and if
// something ever does reach it, the sentence it carries is one a person can
// act on, so it is shown rather than swallowed.
export function useWorkerAuth(sessionId: string | null) {
    const toast = useToast();
    const setAuthData = useAuthStore((state) => state.setAuthData);
    const clearAuth = useAuthStore((state) => state.clearAuth);
    const { workerCode, workerId, workerName, role } = useAuthStore();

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

    /**
     * Take the id out of the address bar. Nothing but the URL — the state that
     * decides whether the forms are still worth drawing is handled separately,
     * because one of the two ways a code dies is not an event at all.
     */
    const stripQrFromUrl = useCallback(() => {
        const url = new URL(window.location.href);
        if (!url.searchParams.has('session')) return;
        url.searchParams.delete('session');
        // replaceState, not a navigation: the person keeps their place, and the
        // dead id does not survive into the back stack either.
        window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
    }, []);

    const forgetQrSession = useCallback(() => {
        setQrRejected(true);
        stripQrFromUrl();
    }, [stripQrFromUrl]);

    /**
     * A code that is still in the address bar and no longer in the server.
     *
     * The QR id survives in history, in a bookmark and on a home screen long
     * after its minute is up. The next person to open that browser — days
     * later, on a shared laptop — was given a login form wired to it: they
     * typed their phone number, pressed «Продовжити», and «QR-код застарів»
     * came back at them for something they had never done (owner report,
     * 26.08.2026). /auth/check already knows, and `hasQrSession` below reads
     * its answer directly, so the screen asks for a fresh scan before anybody
     * types. The URL is the one thing an answer cannot clean up by itself.
     */
    useEffect(() => {
        if (sessionData?.qr_valid === false) stripQrFromUrl();
    }, [sessionData?.qr_valid, stripQrFromUrl]);

    useEffect(() => {
        if (sessionData?.status === 'success') {
            setAuthData({
                workerCode: sessionData.worker_id ?? null,
                workerId: sessionData.worker_pk ?? null,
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

    /**
     * What the table's code did at the login («СК-23»), tied to the code it
     * answered: the same screen goes on to `/cabinet` with no code at all,
     * and an old answer must not be drawn there again.
     */
    const [loginSeat, setLoginSeat] = useState<{ sessionId: string; seat: Seat } | null>(null);

    /**
     * The server's sentence for a code it will not take, said in place over
     * the form («СК-23»), a used code or a screen that is gone. A toast
     * would leave the form looking as if the next try could work.
     */
    const [qrRefusal, setQrRefusal] = useState<string | null>(null);

    /**
     * The server could not find the number typed («СК-55», E4). The code is
     * still alive, so this is a line under the field that stays until the
     * person changes the number: a toast used to vanish in six seconds,
     * before anybody had read which digit to check.
     */
    const [numberRefusal, setNumberRefusal] = useState<string | null>(null);

    /**
     * The new phone's wait («СК-30»). Held in memory on purpose: a reload lands
     * on the form, and the next login either finds the phone vouched for and
     * goes straight in, or answers with the same question again.
     */
    const [newPhone, setNewPhone] = useState<NewPhoneWait | null>(null);

    // 401 means the QR session is gone; 409 that a table's code is another
    // device's or its screen stopped answering. Either way this code is dead
    // for this phone, and the sentence stays on screen.
    //
    // 404 is a number nobody holds («СК-55», E4): the code is still good, so
    // only the number is wrong, and the line stays until it is changed.
    //
    // 429 and 503 («СК-30»: too many new-phone requests, the confirmation
    // cannot be asked right now) leave the code alive, and the person has to
    // read how long to wait, so the sentence stays on screen too.
    const handleAuthError = useCallback(
        (error: Error) => {
            if (error instanceof ApiError && (error.status === 401 || error.status === 409)) {
                forgetQrSession();
                setQrRefusal(error.message || SCREEN_SHOWS_NO_CODE);
                return;
            }
            if (error instanceof ApiError && error.status === 404) {
                setNumberRefusal(error.message || NUMBER_NOT_FOUND);
                return;
            }
            if (error instanceof ApiError && (error.status === 429 || error.status === 503)) {
                setQrRefusal(error.message || describeSessionFailure(error));
                return;
            }
            toast.error(error.message || 'Сервер не відповідає', 6000);
        },
        [forgetQrSession, toast],
    );

    /** The login's success, from `/auth/login` or from the new phone's poll. */
    const signIn = (data: AuthResponse) => {
        if (data.seat && sessionId) setLoginSeat({ sessionId, seat: data.seat });
        setAuthData({
            workerCode: data.worker_id ?? null,
            workerId: data.worker_pk ?? null,
            workerName: data.worker_name ?? null,
            role: data.role ?? null,
            hasTg: data.has_tg ?? false,
        });
    };

    const login = (contact_info: string) => {
        setQrRefusal(null);
        setNumberRefusal(null);
        loginMutation.mutate(
            { session_id: sessionId || '', contact_info },
            {
                onSuccess: (data) => {
                    if (data.status === 'success') {
                        signIn(data);
                    } else if (data.status === 'confirm_device' && data.request_id) {
                        setNewPhone({
                            requestId: data.request_id,
                            title: data.title ?? '',
                            line: data.line ?? '',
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
        /** The card's own id, or null until a session answer has named it («И-6h»). */
        workerId: workerId ?? null,
        workerName: workerName || '',
        role: role || '',
        /**
         * Whether this browser holds a QR session the server might still honour.
         * Without one the login form is pointless — every submit ends in the
         * same 401 — so the screen asks for a scan instead.
         *
         * Two ways to lose it: a submit came back 401 (`qrRejected`), or the
         * check said outright that the id is spent (`qr_valid: false`). Read
         * rather than stored, so an older server that says nothing at all
         * leaves the code alone instead of costing a needless walk to the
         * tablet.
         */
        hasQrSession: Boolean(sessionId) && !qrRejected && sessionData?.qr_valid !== false,
        isSubmitting: loginMutation.isPending,
        login,
        /**
         * What the scanned table code did («СК-23»): the login's answer, else
         * the check's. Null with no code, for the wall kiosk's code, and on an
         * older server.
         */
        seat:
            (loginSeat?.sessionId === sessionId ? loginSeat.seat : null) ??
            (sessionId ? (sessionData?.seat ?? null) : null),
        /** The server's refusal of the scanned code, to say over the form. */
        qrRefusal,
        /** The number nobody holds («СК-55», E4), to say under the field. */
        numberRefusal,
        /** The person changed the number: the line about the old one goes. */
        clearNumberRefusal: () => setNumberRefusal(null),
        /** This phone is waiting for somebody to vouch for it («СК-30»). */
        newPhone,
        /** The poll came back with the finished login. */
        finishNewPhone: (data: AuthResponse) => {
            setNewPhone(null);
            signIn(data);
        },
        /**
         * Back to the form. `codeIsDead` when the server said to scan again: the
         * form then asks for a fresh code instead of offering the spent one.
         */
        leaveNewPhone: (codeIsDead: boolean) => {
            setNewPhone(null);
            if (codeIsDead) forgetQrSession();
        },
    };
}
