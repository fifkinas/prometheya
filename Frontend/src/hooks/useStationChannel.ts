import { useEffect, useRef, useState } from 'react';
import { useQueryClient, type QueryKey } from '@tanstack/react-query';

import { noteServerBuild } from '@/lib/appUpdate';

/**
 * Live updates for one production topic — a station's `station:<code>` or the
 * plant-wide `production` panel — over the /ws the kiosk already holds.
 *
 * The dashboard channel's idea (useDashboardChannel.ts), narrowed to a topic:
 * the server says "something behind this topic changed" and every query the
 * screen named is refetched through its own gated endpoint. The socket never
 * carries the numbers, so it never has to know who may see them.
 *
 * `isLive` turns true only on the server's ack for THIS topic. A refused
 * subscription (off the LAN, a locked kiosk) keeps its socket and the screen
 * stays on the caller's `refetchInterval`. That interval stays in place even
 * when live — stations 30 s, the dashboard 120 s — because a socket can die
 * quietly, and a screen that looks live while showing stale numbers is worse
 * than a slow one.
 *
 * «СК-21»: the server's `subscribed` and every `ping` name the build it runs
 * (`build_id`); the channel hands it to `noteServerBuild`, so a screen learns
 * of a deploy within one ping instead of at the next 5-minute check.
 */

const WS_PROTOCOL = location.protocol === 'https:' ? 'wss:' : 'ws:';
const WS_URL = `${WS_PROTOCOL}//${location.host}/ws`;

// Stations on one switch lose the network together; a fixed delay would bring
// them back in lockstep, every retry landing on the server in the same
// instant. The jitter spreads them over a second.
const RECONNECT_BASE_MS = 3_000;
const RECONNECT_JITTER_MS = 500;

function reconnectDelay(): number {
    return Math.round(RECONNECT_BASE_MS + (Math.random() * 2 - 1) * RECONNECT_JITTER_MS);
}

export interface ChannelMessage {
    type?: string;
    topic?: unknown;
    [field: string]: unknown;
}

/** Sends one frame on the channel's socket as it is right now. */
export type ChannelSend = (payload: Record<string, unknown>) => void;

/**
 * A second passenger on the same socket («СК-9a»: the station's login code).
 *
 * The channel keeps its own four frame types and hands every other one here,
 * so a sibling hook can speak its own protocol without a second connection
 * per station. `send` arrives with `onOpen` — on every open, so a reconnect is
 * a fresh start for the passenger too — and is dead after `onClose`.
 */
export interface ChannelListener {
    onOpen?: (send: ChannelSend) => void;
    onMessage?: (message: ChannelMessage) => void;
    onClose?: () => void;
}

/**
 * `minIntervalMs` («ЗВ-2»): at most one refetch in that window, the last
 * update of a burst never lost (it lands when the window ends). A screen whose
 * read is heavy — the board «В роботі» answers a whole queue with its dates —
 * would otherwise restart that read on every scan of a busy floor, and a
 * refetch cancelled by the next scan never lands at all.
 */
export interface ChannelOptions {
    minIntervalMs?: number;
}

export function useStationChannel(
    topic: string,
    keys: readonly QueryKey[],
    enabled: boolean,
    listener?: ChannelListener,
    options?: ChannelOptions,
): boolean {
    const queryClient = useQueryClient();
    const [isLive, setIsLive] = useState(false);

    // Latest-ref, for the reason `keysRef` gives: a listener rebuilt on every
    // render must not reopen the connection.
    const listenerRef = useRef(listener);
    useEffect(() => {
        listenerRef.current = listener;
    }, [listener]);

    // The keys are only read inside the socket callback, so they are kept out
    // of the effect below: a caller passing a fresh array literal on every
    // render — the same keys or a new day's — must not reopen the connection.
    // Written in an effect, not during render, for the React Compiler.
    const keysRef = useRef(keys);
    useEffect(() => {
        keysRef.current = keys;
    }, [keys]);

    const minIntervalMs = options?.minIntervalMs ?? 0;

    useEffect(() => {
        if (!enabled) return;

        let socket: WebSocket | null = null;
        // The coalescing of `minIntervalMs`: when the last refetch was asked,
        // and the one waiting for the window to end.
        let lastRefetch = Number.NEGATIVE_INFINITY;
        let pendingRefetch: ReturnType<typeof setTimeout> | null = null;
        const refetch = () => {
            lastRefetch = Date.now();
            for (const queryKey of keysRef.current) {
                void queryClient.invalidateQueries({ queryKey });
            }
        };
        const refetchSoon = () => {
            if (minIntervalMs <= 0) {
                refetch();
                return;
            }
            if (pendingRefetch !== null) return;
            const wait = lastRefetch + minIntervalMs - Date.now();
            if (wait <= 0) {
                refetch();
                return;
            }
            pendingRefetch = setTimeout(() => {
                pendingRefetch = null;
                if (!closedByUs) refetch();
            }, wait);
        };
        let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
        // Also what silences this effect's sockets once it is cleaned up: a
        // browser delivers `close` after the fact, and a late event from the
        // previous topic's socket must not touch the new one's state.
        let closedByUs = false;

        const connect = () => {
            if (closedByUs) return;

            const current = new WebSocket(WS_URL);
            socket = current;
            // Per socket, for the passenger's `send` below.
            let isOpen = false;

            current.onopen = () => {
                if (closedByUs) return;
                // Sent on every open, so a reconnect subscribes again: the
                // server's subscription lived on the socket that died.
                current.send(JSON.stringify({ action: 'subscribe', topic }));
                isOpen = true;
                // Bound to THIS socket: after a reconnect the old one's send
                // goes nowhere instead of into a connection that is gone.
                listenerRef.current?.onOpen?.((payload) => {
                    if (isOpen && !closedByUs) current.send(JSON.stringify(payload));
                });
            };

            current.onmessage = (event) => {
                if (closedByUs) return;
                let message: ChannelMessage;
                try {
                    message = JSON.parse(event.data as string) as ChannelMessage;
                } catch {
                    return;
                }

                switch (message.type) {
                    case 'ping':
                        // The server drops sockets that say nothing for 60 s.
                        current.send(JSON.stringify({ action: 'pong' }));
                        noteServerBuild(message.build_id);
                        break;
                    case 'subscribed':
                        if (message.topic === topic) setIsLive(true);
                        noteServerBuild(message.build_id);
                        break;
                    case 'subscribe_error':
                        // Not fatal: the poll still refreshes the screen, slower.
                        if (message.topic === topic) setIsLive(false);
                        break;
                    case 'topic_update':
                        if (message.topic !== topic) break;
                        refetchSoon();
                        break;
                    default:
                        // Not the channel's: the passenger's, or nobody's.
                        listenerRef.current?.onMessage?.(message);
                }
            };

            current.onclose = () => {
                isOpen = false;
                if (closedByUs) return;
                listenerRef.current?.onClose?.();
                setIsLive(false);
                reconnectTimer = setTimeout(connect, reconnectDelay());
            };

            current.onerror = () => current.close();
        };

        connect();

        return () => {
            closedByUs = true;
            if (reconnectTimer) clearTimeout(reconnectTimer);
            if (pendingRefetch) clearTimeout(pendingRefetch);
            socket?.close();
            setIsLive(false);
        };
    }, [topic, enabled, queryClient, minIntervalMs]);

    return isLive;
}
