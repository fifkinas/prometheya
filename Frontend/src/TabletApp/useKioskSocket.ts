import { useState, useEffect, useRef, useCallback } from 'react';
import { QR_REFRESH_MS } from '@/hooks/useStationLoginQr';
import type { ServerMessage, AppStep } from '../types';

const wsProtocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
const WS_URL = `${wsProtocol}//${location.host}/ws`;

// QR_REFRESH_MS (90 s) refreshes the QR noticeably before it expires on the
// server (QR_SESSION_TTL = 300 s), leaving room for the network and
// reconnects. One constant for the kiosk and the station page («СК-9a»).

export interface KioskSocketHandlers {
    onAuthSuccess: (data: Extract<ServerMessage, { type: 'auth_success' }>) => void;
    onPrintProcessing: () => void;
    onPrintSuccess: () => void;
    onPrintError: (message: string) => void;
    /** Called 5 s after a print outcome to hand the screen back to the QR. */
    resetToStart: () => void;
    /** The server refused: this device has not been unlocked as a kiosk. */
    onKioskLocked: () => void;
}

/**
 * The tablet's WebSocket: connect, reconnect after 3 s, answer pings, keep the
 * QR session fresh, and hand domain messages to the caller's handlers.
 */
export function useKioskSocket(currentStep: AppStep, handlers: KioskSocketHandlers) {
    const [isConnected, setIsConnected] = useState<boolean>(false);
    const [wsSessionId, setWsSessionId] = useState<string>('loading');

    const wsRef = useRef<WebSocket | null>(null);
    const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    // The countdown that hands the screen back to the QR after a print
    // outcome. It was fire-and-forget: two prints inside five seconds and the
    // FIRST timer yanked the screen away mid-flow, and on a tablet that runs
    // for weeks it also fired after unmount. Held in a ref so the next outcome
    // replaces it and the cleanup can cancel it.
    const resetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const isUnmounted = useRef<boolean>(false);
    // The connect routine lives inside the effect below; `reconnect` needs to
    // call it from the outside, which is what this ref is for.
    const connectRef = useRef<(() => void) | null>(null);

    const scheduleReset = useCallback((run: () => void) => {
        if (resetTimerRef.current) clearTimeout(resetTimerRef.current);
        resetTimerRef.current = setTimeout(() => {
            resetTimerRef.current = null;
            if (isUnmounted.current) return;
            run();
        }, 5000);
    }, []);

    // Latest-ref so the socket connects exactly once: the handlers object is
    // rebuilt every render, and putting it in the connection effect's
    // dependencies would tear the connection down on each one.
    const handlersRef = useRef(handlers);
    useEffect(() => {
        handlersRef.current = handlers;
    });

    useEffect(() => {
        isUnmounted.current = false;

        const connectWebSocket = () => {
            if (isUnmounted.current) return;
            const ws = new WebSocket(WS_URL);
            wsRef.current = ws;

            ws.onopen = () => {
                setIsConnected(true);
                ws.send(JSON.stringify({ action: 'get_qr' }));
            };

            ws.onmessage = (event) => {
                const data = JSON.parse(event.data as string) as ServerMessage;
                switch (data.type) {
                    case 'ping':
                        ws.send(JSON.stringify({ action: 'pong' }));
                        break;
                    case 'new_qr':
                        setWsSessionId(data.session_id);
                        break;
                    case 'auth_success':
                        handlersRef.current.onAuthSuccess(data);
                        break;
                    case 'print_processing':
                        handlersRef.current.onPrintProcessing();
                        break;
                    case 'print_success':
                        handlersRef.current.onPrintSuccess();
                        scheduleReset(() => {
                            // Closes over THIS socket: after a reconnect the old
                            // one is not OPEN, and the fresh QR request is skipped
                            // rather than sent into a session the server replaced.
                            if (ws.readyState === WebSocket.OPEN)
                                ws.send(JSON.stringify({ action: 'get_qr' }));
                            handlersRef.current.resetToStart();
                        });
                        break;
                    case 'print_error':
                        handlersRef.current.onPrintError(data.message);
                        scheduleReset(() => handlersRef.current.resetToStart());
                        break;
                    case 'kiosk_locked':
                        handlersRef.current.onKioskLocked();
                        break;
                }
            };

            ws.onclose = () => {
                setIsConnected(false);
                if (!isUnmounted.current) {
                    if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
                    reconnectTimerRef.current = setTimeout(connectWebSocket, 3000);
                }
            };

            ws.onerror = () => ws.close();
        };

        connectRef.current = connectWebSocket;
        connectWebSocket();

        return () => {
            isUnmounted.current = true;
            if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
            if (resetTimerRef.current) clearTimeout(resetTimerRef.current);
            wsRef.current?.close();
        };
    }, [scheduleReset]);

    // Reissuing the QR code on a timer.
    // On the server the session is single-use and lives for QR_SESSION_TTL (300 s by
    // default), so the code on screen has to be refreshed EARLY. Otherwise the tablet
    // would display an already-invalid QR for hours, and a worker would be turned
    // away instead of signed in (invariant 25: QR_REFRESH_MS stays under the TTL).
    useEffect(() => {
        if (currentStep !== 'QR_SCAN') return;

        const requestQr = () => {
            const ws = wsRef.current;
            if (ws?.readyState === WebSocket.OPEN) {
                ws.send(JSON.stringify({ action: 'get_qr' }));
            }
        };

        requestQr();
        const intervalId = setInterval(requestQr, QR_REFRESH_MS);
        return () => clearInterval(intervalId);
    }, [currentStep, isConnected]);

    /** Send if the socket is open; silently a no-op otherwise, like before the split. */
    const send = useCallback((payload: Record<string, unknown>) => {
        if (wsRef.current?.readyState === WebSocket.OPEN) {
            wsRef.current.send(JSON.stringify(payload));
        }
    }, []);

    /**
     * Drop the current socket and open a new one at once.
     *
     * The kiosk cookie is read from the handshake headers, so the server
     * decides once per connection whether this device is a tablet. After the
     * password is accepted the open socket still carries the old answer, and
     * only a new handshake sends the fresh cookie. Waiting out the ordinary
     * three-second reconnect would leave the tablet on a blank screen right
     * after a correct password.
     */
    const reconnect = useCallback(() => {
        if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
        const ws = wsRef.current;
        if (ws) {
            // Detached first: otherwise its onclose schedules a SECOND
            // connection three seconds behind the one opened here.
            ws.onclose = null;
            ws.onerror = null;
            ws.close();
        }
        // Said out loud because the detached onclose above will not: without
        // it the QR screen keeps claiming a live connection and renders the
        // previous session id, which is a code that no longer opens anything.
        setIsConnected(false);
        connectRef.current?.();
    }, []);

    return { isConnected, wsSessionId, send, reconnect };
}
