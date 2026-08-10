import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';

/**
 * Live updates for the management dashboards, over the WebSocket the kiosk
 * already uses.
 *
 * The director's panel used to fire seven parallel requests every 15 seconds,
 * on every open screen, for a whole shift — overwhelmingly to receive exactly
 * what it already had. Now the backend says "something changed" and the screen
 * refetches once, so an attendance edit shows up in about a second instead of
 * up to fifteen, and an idle panel costs nothing at all.
 *
 * The socket carries a *signal*, never data: the dashboard is assembled from
 * endpoints with different permissions, and pushing their payloads down a
 * channel would mean reimplementing that authorization inside the message bus.
 * Refetching keeps one place in charge of who may see what.
 *
 * The caller keeps a slow `refetchInterval` as a safety net. A socket can die
 * quietly — a proxy idle-timeout, a sleeping laptop — and a dashboard that
 * looks alive while showing this morning's numbers is worse than a slow one.
 */

const WS_PROTOCOL = location.protocol === 'https:' ? 'wss:' : 'ws:';
const WS_URL = `${WS_PROTOCOL}//${location.host}/ws`;

const RECONNECT_DELAY_MS = 5_000;

export function useDashboardChannel(queryKey: readonly unknown[], enabled: boolean): boolean {
    const queryClient = useQueryClient();
    const [isLive, setIsLive] = useState(false);

    // The key is only ever read inside the socket callback, so it must not
    // re-open the connection when the caller passes a fresh array literal.
    // Written in an effect rather than during render: mutating a ref while
    // rendering is a Rules of React violation, and the React Compiler is on.
    const queryKeyRef = useRef(queryKey);
    useEffect(() => {
        queryKeyRef.current = queryKey;
    }, [queryKey]);

    useEffect(() => {
        if (!enabled) return;

        let socket: WebSocket | null = null;
        let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
        let closedByUs = false;

        const connect = () => {
            if (closedByUs) return;

            socket = new WebSocket(WS_URL);

            socket.onopen = () => {
                // The cookie rides along with the handshake; the server checks
                // it and refuses the subscription if this is not management.
                socket?.send(JSON.stringify({ action: 'subscribe_dashboard' }));
            };

            socket.onmessage = (event) => {
                let message: { type?: string } = {};
                try {
                    message = JSON.parse(event.data as string) as { type?: string };
                } catch {
                    return;
                }

                switch (message.type) {
                    case 'ping':
                        // The server drops sockets that say nothing for 60 s.
                        socket?.send(JSON.stringify({ action: 'pong' }));
                        break;
                    case 'subscribed':
                        setIsLive(true);
                        break;
                    case 'subscribe_error':
                        // Not fatal: the polling fallback still refreshes the
                        // screen, it just does so more slowly.
                        setIsLive(false);
                        break;
                    case 'dashboard_update':
                        void queryClient.invalidateQueries({ queryKey: queryKeyRef.current });
                        break;
                }
            };

            socket.onclose = () => {
                setIsLive(false);
                if (closedByUs) return;
                reconnectTimer = setTimeout(connect, RECONNECT_DELAY_MS);
            };

            socket.onerror = () => socket?.close();
        };

        connect();

        return () => {
            closedByUs = true;
            if (reconnectTimer) clearTimeout(reconnectTimer);
            socket?.close();
        };
    }, [enabled, queryClient]);

    return isLive;
}
