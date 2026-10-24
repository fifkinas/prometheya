import { useEffect, useRef, useState } from 'react';

import type { ChannelListener, ChannelSend } from './useStationChannel';

/**
 * The phone-login code on a station page («СК-9a», 24.10.2026).
 *
 * Every phone login spends a live QR session, and the wall kiosk `/tablet`
 * used to be the only screen that asked for one. The station page already
 * holds a `/ws` under the kiosk cookie, and the server issues a code on any
 * socket with a valid kiosk cookie — so the code rides that socket as a
 * passenger of `useStationChannel` (no second connection per station, no new
 * endpoint). The caller passes `listener` to the channel and draws the rest.
 *
 * `get_qr` goes out on every open (a reconnect included), every
 * QR_REFRESH_MS, and at once after `auth_success` — the server spent that
 * code (GETDEL), so the next person needs a new one now, not in 90 s.
 */

/**
 * How often the code is redrawn. Invariant 25: below the server's
 * QR_SESSION_TTL (300 s, `services/ws_manager.py`), or the screen would show a
 * dead code. The wall kiosk reads the same constant.
 */
export const QR_REFRESH_MS = 90_000;

/** How long «Вхід виконано» stays at the card after a phone signed in. */
export const SIGNED_IN_STRIP_MS = 6_000;

export interface StationSignIn {
    /** Empty when the server sent none — a hidden worker («СК-9a»). */
    name: string;
}

export interface StationLoginQr {
    listener: ChannelListener;
    /** The code on screen; null until the server sent one, or after the socket closed. */
    sessionId: string | null;
    /** Set for six seconds after a phone signed in with this station's code. */
    signedIn: StationSignIn | null;
    /** The server refused the kiosk: the page's own lock card takes over. */
    locked: boolean;
}

interface Outputs {
    code: (sessionId: string | null) => void;
    signedIn: (signIn: StationSignIn | null) => void;
    locked: (locked: boolean) => void;
}

/**
 * The protocol, outside React: timers in a closure rather than in refs, so
 * the channel's callbacks never read component state that a render has not
 * caught up with.
 */
function createLoginQr(out: Outputs) {
    let send: ChannelSend | null = null;
    let refreshTimer: ReturnType<typeof setTimeout> | null = null;
    let stripTimer: ReturnType<typeof setTimeout> | null = null;

    const stopRefresh = () => {
        if (refreshTimer) clearTimeout(refreshTimer);
        refreshTimer = null;
    };

    // Re-armed from every request, so the code that replaced a spent one
    // also lives its full 90 s on screen.
    const requestQr = () => {
        stopRefresh();
        if (!send) return;
        send({ action: 'get_qr' });
        refreshTimer = setTimeout(requestQr, QR_REFRESH_MS);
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
            out.code(null);
        },
        onMessage(message) {
            switch (message.type) {
                case 'new_qr':
                    if (typeof message.session_id === 'string' && message.session_id !== '') {
                        out.code(message.session_id);
                    }
                    break;
                case 'auth_success': {
                    const name =
                        typeof message.worker_full_name === 'string'
                            ? message.worker_full_name.trim()
                            : '';
                    out.signedIn({ name });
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
                    out.code(null);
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

export function useStationLoginQr(onLocked?: () => void): StationLoginQr {
    const [sessionId, setSessionId] = useState<string | null>(null);
    const [signedIn, setSignedIn] = useState<StationSignIn | null>(null);
    const [locked, setLocked] = useState(false);

    const onLockedRef = useRef(onLocked);
    useEffect(() => {
        onLockedRef.current = onLocked;
    }, [onLocked]);

    // Built once: the channel holds the listener by ref, and a new machine per
    // render would orphan the timers of the last one.
    const [machine] = useState(() =>
        createLoginQr({ code: setSessionId, signedIn: setSignedIn, locked: setLocked }),
    );

    useEffect(() => {
        if (locked) onLockedRef.current?.();
    }, [locked]);

    // Not permanent: under StrictMode the channel reopens its socket after
    // this runs, and its onOpen hands the machine a live `send` again.
    useEffect(() => machine.dispose, [machine]);

    return { listener: machine.listener, sessionId, signedIn, locked };
}
