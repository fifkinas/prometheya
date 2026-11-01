import { useEffect, useRef, useState } from 'react';

import type { ChannelListener, ChannelSend } from './useStationChannel';

/**
 * The table's one code on a station page («СК-23», P-10 D1; the socket since
 * «СК-9a»).
 *
 * The station page already holds a `/ws` under the kiosk cookie, so the code
 * rides that socket as a passenger of `useStationChannel` (no second
 * connection per station). The caller passes `listener` to the channel and
 * draws the rest.
 *
 * `get_table_qr` goes out on every open (a reconnect included), every
 * `refresh_ms` the server named (30 s), at once on `qr_claimed` — the first
 * phone has the code open, so the person behind in the queue needs the next
 * one now — and at once after `auth_success`, when that phone sat down. The
 * table is the server's word (the kiosk cookie's `tbl`): the page's code is
 * only compared against it, and a mismatch comes back as `table_qr_error`
 * with a sentence the screen shows as it is.
 */

/**
 * The wall kiosk's redraw (`TabletApp/useKioskSocket.ts`). Invariant 25:
 * below the server's QR_SESSION_TTL (300 s, `services/ws_manager.py`).
 */
export const QR_REFRESH_MS = 90_000;

/**
 * The table code's redraw when the server names none («СК-23»): below
 * `TABLE_QR_TTL` (60 s), invariant 25 again — the code lives 60 s unscanned.
 */
export const TABLE_QR_REFRESH_MS = 30_000;

/** The shortest and the longest redraw the page accepts from a frame; anything else is the default. */
const REFRESH_FLOOR_MS = 5_000;
const REFRESH_CEILING_MS = 55_000;

/** How long «Вхід виконано — … за столом» stays after a phone sat down. */
export const SIGNED_IN_STRIP_MS = 6_000;

export interface StationSignIn {
    /** Empty when the server sent none — a hidden worker («СК-9a»). */
    name: string;
    /** The phone sat down at this table — the only kind of sign-in a table's code makes. */
    seated: boolean;
}

export interface StationLoginQr {
    listener: ChannelListener;
    /** The code on screen; null until the server sent one, or after the socket closed. */
    sessionId: string | null;
    /** Set for six seconds after a phone signed in with this station's code. */
    signedIn: StationSignIn | null;
    /** The server refused the kiosk: the page's own lock card takes over. */
    locked: boolean;
    /**
     * The server's sentence when it will not draw this table's code
     * («Станція не знає свого стола…» and the like), shown in the code's
     * place as it came.
     */
    error: string | null;
}

interface Outputs {
    code: (sessionId: string | null) => void;
    signedIn: (signIn: StationSignIn | null) => void;
    locked: (locked: boolean) => void;
    error: (message: string | null) => void;
}

/**
 * The protocol, outside React: timers in a closure rather than in refs, so
 * the channel's callbacks never read component state that a render has not
 * caught up with.
 */
function createLoginQr(workplaceCode: string, out: Outputs) {
    let send: ChannelSend | null = null;
    let refreshTimer: ReturnType<typeof setTimeout> | null = null;
    let stripTimer: ReturnType<typeof setTimeout> | null = null;
    let refreshMs = TABLE_QR_REFRESH_MS;
    /** The code on screen, so a `qr_claimed` about an older one redraws nothing. */
    let current: string | null = null;

    const showCode = (sessionId: string | null) => {
        current = sessionId;
        out.code(sessionId);
    };

    const stopRefresh = () => {
        if (refreshTimer) clearTimeout(refreshTimer);
        refreshTimer = null;
    };

    // Re-armed from every request, so the code that replaced a claimed one
    // also lives its full interval on screen.
    const requestQr = () => {
        stopRefresh();
        if (!send) return;
        send({ action: 'get_table_qr', workplace_code: workplaceCode });
        refreshTimer = setTimeout(requestQr, refreshMs);
    };

    const listener: ChannelListener = {
        onOpen(socketSend) {
            send = socketSend;
            out.locked(false);
            requestQr();
        },
        onClose() {
            send = null;
            stopRefresh();
            // The reconnect asks for a fresh one in three seconds; a code
            // drawn on a socket that is gone is not shown meanwhile.
            showCode(null);
        },
        onMessage(message) {
            switch (message.type) {
                case 'new_table_qr':
                    if (typeof message.session_id === 'string' && message.session_id !== '') {
                        const named = message.refresh_ms;
                        if (
                            typeof named === 'number' &&
                            named >= REFRESH_FLOOR_MS &&
                            named <= REFRESH_CEILING_MS
                        ) {
                            refreshMs = named;
                        }
                        out.error(null);
                        showCode(message.session_id);
                    }
                    break;
                case 'table_qr_error':
                    // The refresh stays armed: a station bound to its table
                    // in «Пристрої» meanwhile draws its code on the next ask.
                    showCode(null);
                    out.error(
                        typeof message.message === 'string' && message.message !== ''
                            ? message.message
                            : 'Станція не отримала код стола — оновіть сторінку',
                    );
                    break;
                case 'qr_claimed':
                    if (message.session_id === current) requestQr();
                    break;
                case 'auth_success': {
                    const name =
                        typeof message.worker_full_name === 'string'
                            ? message.worker_full_name.trim()
                            : '';
                    out.signedIn({ name, seated: message.seated === true });
                    if (stripTimer) clearTimeout(stripTimer);
                    stripTimer = setTimeout(() => {
                        stripTimer = null;
                        out.signedIn(null);
                    }, SIGNED_IN_STRIP_MS);
                    requestQr();
                    break;
                }
                case 'kiosk_locked':
                    // Asking again would only be refused again; the next
                    // socket (after the password) starts over in onOpen.
                    stopRefresh();
                    showCode(null);
                    out.locked(true);
                    break;
                // Anything else (the kiosk's print frames) is not this screen's.
            }
        },
    };

    const dispose = () => {
        stopRefresh();
        if (stripTimer) clearTimeout(stripTimer);
        stripTimer = null;
        send = null;
    };

    return { listener, dispose };
}

export function useStationLoginQr(workplaceCode: string, onLocked?: () => void): StationLoginQr {
    const [sessionId, setSessionId] = useState<string | null>(null);
    const [signedIn, setSignedIn] = useState<StationSignIn | null>(null);
    const [locked, setLocked] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const onLockedRef = useRef(onLocked);
    useEffect(() => {
        onLockedRef.current = onLocked;
    }, [onLocked]);

    // Built once: the channel holds the listener by ref, and a new machine per
    // render would orphan the timers of the last one. The page is keyed by
    // its table, so the code it was built with is the one it keeps.
    const [machine] = useState(() =>
        createLoginQr(workplaceCode, {
            code: setSessionId,
            signedIn: setSignedIn,
            locked: setLocked,
            error: setError,
        }),
    );

    useEffect(() => {
        if (locked) onLockedRef.current?.();
    }, [locked]);

    // Not permanent: under StrictMode the channel reopens its socket after
    // this runs, and its onOpen hands the machine a live `send` again.
    useEffect(() => machine.dispose, [machine]);

    return { listener: machine.listener, sessionId, signedIn, locked, error };
}
