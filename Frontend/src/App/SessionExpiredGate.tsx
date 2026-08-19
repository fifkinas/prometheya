import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';

import { setSessionExpiredHandler } from '@/api/client';
import { BlockingOverlay } from '@/components/ui';

/**
 * Unattended screens, where there is nobody to sign in again.
 *
 * The wall tablet holds no personal session at all — its identity is the kiosk
 * cookie and the WebSocket — and the shop-floor display runs for a whole shift
 * with no keyboard in the room. Throwing either of them onto a login form
 * because one request answered 401 would take the kiosk off the QR screen and
 * stop the line, which is a far worse failure than the empty table this gate
 * exists to replace.
 */
const UNATTENDED_ROUTES = ['/tablet', '/tv'];

/** How long the notice stays up before the login form replaces it. */
const NOTICE_MS = 1600;

/**
 * Turns a dead session into one clear sentence and a trip back to the login.
 *
 * A session dies for two ordinary reasons: the cookie aged out, or somebody
 * changed this person's role and the token_version bump retired every cookie
 * minted before it. Either way the browser keeps sending the old cookie, every
 * request answers 401, and the screens quietly empty — the owner met exactly
 * this and read it as data loss (report, 19.08.2026).
 *
 * Changing your OWN role no longer lands here: the server hands back a fresh
 * cookie in the same response (see the role endpoint in `api/routers/admin.py`).
 */
export function SessionExpiredGate() {
    const navigate = useNavigate();
    const location = useLocation();
    const queryClient = useQueryClient();
    const [expired, setExpired] = useState(false);

    // The client fires on every failing request, and a panel fails a handful at
    // once. Without this the timer below would be scheduled once per answer.
    const handledRef = useRef(false);

    // Read through a ref so the effect that subscribes does not depend on the
    // current path: re-subscribing on every navigation would drop the handler
    // for the instant between cleanup and re-registration.
    const pathRef = useRef(location.pathname);
    useEffect(() => {
        pathRef.current = location.pathname;
    }, [location.pathname]);

    const handleExpired = useCallback(() => {
        if (handledRef.current) return;
        if (UNATTENDED_ROUTES.some((route) => pathRef.current.startsWith(route))) return;
        handledRef.current = true;
        setExpired(true);
    }, []);

    useEffect(() => {
        setSessionExpiredHandler(handleExpired);
        return () => setSessionExpiredHandler(null);
    }, [handleExpired]);

    useEffect(() => {
        if (!expired) return;
        const timer = setTimeout(() => {
            // Cleared, not invalidated: the cache belongs to the session that
            // just ended, and whoever signs in next must not see a flash of the
            // previous person's shift while their own data loads.
            queryClient.clear();
            setExpired(false);
            handledRef.current = false;
            void navigate('/');
        }, NOTICE_MS);
        return () => clearTimeout(timer);
    }, [expired, navigate, queryClient]);

    if (!expired) return null;

    return (
        <BlockingOverlay
            label="Сесію завершено"
            hint="Зараз відкриється сторінка входу. Увійдіть знову, щоб продовжити роботу."
        />
    );
}
