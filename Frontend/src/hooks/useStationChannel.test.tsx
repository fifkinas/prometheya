import type { ReactNode } from 'react';
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { QueryClient, QueryClientProvider, type QueryKey } from '@tanstack/react-query';

import * as appUpdate from '@/lib/appUpdate';

import { useStationChannel } from './useStationChannel';

/** A minimal WebSocket that a test can drive. */
class FakeSocket {
    static instances: FakeSocket[] = [];

    url: string;
    sent: string[] = [];
    closed = false;
    onopen: (() => void) | null = null;
    onmessage: ((e: { data: string }) => void) | null = null;
    onclose: (() => void) | null = null;
    onerror: (() => void) | null = null;

    constructor(url: string) {
        this.url = url;
        FakeSocket.instances.push(this);
    }

    send(payload: string) {
        this.sent.push(payload);
    }

    close() {
        this.closed = true;
        this.onclose?.();
    }

    // Test helpers
    open() {
        act(() => this.onopen?.());
    }

    receive(message: unknown) {
        act(() => this.onmessage?.({ data: JSON.stringify(message) }));
    }

    /** The server or the network ends the connection, not the hook. */
    drop() {
        act(() => this.onclose?.());
    }

    frames(): unknown[] {
        return this.sent.map((s) => JSON.parse(s) as unknown);
    }
}

function wrapper(client: QueryClient) {
    return ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
}

const STATION = 'station:weld_1';
const KEYS: QueryKey[] = [
    ['production', 'station', 'weld_1'],
    ['production', 'dashboard'],
];

let queryClient: QueryClient;

beforeEach(() => {
    FakeSocket.instances = [];
    vi.stubGlobal('WebSocket', FakeSocket);
    queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
});

afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    queryClient.clear();
});

function renderChannel(topic = STATION, keys: readonly QueryKey[] = KEYS, enabled = true) {
    return renderHook(() => useStationChannel(topic, keys, enabled), {
        wrapper: wrapper(queryClient),
    });
}

describe('useStationChannel', () => {
    it('does not open a socket while disabled', () => {
        renderChannel(STATION, KEYS, false);
        expect(FakeSocket.instances).toHaveLength(0);
    });

    it('subscribes to its topic as soon as the connection opens', () => {
        renderChannel();

        const socket = FakeSocket.instances[0]!;
        socket.open();

        expect(socket.frames()).toEqual([{ action: 'subscribe', topic: STATION }]);
    });

    it('is live only after the ack for its own topic', () => {
        const { result } = renderChannel();
        const socket = FakeSocket.instances[0]!;
        socket.open();
        expect(result.current).toBe(false);

        socket.receive({ type: 'subscribed', topic: 'production' });
        expect(result.current).toBe(false);

        socket.receive({ type: 'subscribed', topic: STATION });
        expect(result.current).toBe(true);
    });

    it('a refused subscription leaves the channel not live and the socket open', () => {
        const { result } = renderChannel();
        const socket = FakeSocket.instances[0]!;
        socket.open();

        socket.receive({
            type: 'subscribe_error',
            topic: STATION,
            message: 'Стіл заблоковано. Введіть пароль планшета.',
        });

        expect(result.current).toBe(false);
        expect(socket.closed).toBe(false);
    });

    it('an update for its topic invalidates every key it was given', () => {
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
        renderChannel();
        const socket = FakeSocket.instances[0]!;
        socket.open();

        socket.receive({ type: 'topic_update', topic: STATION, reason: 'scan' });

        expect(invalidate).toHaveBeenCalledTimes(2);
        expect(invalidate).toHaveBeenCalledWith({ queryKey: KEYS[0] });
        expect(invalidate).toHaveBeenCalledWith({ queryKey: KEYS[1] });
    });

    it('with minIntervalMs a burst of updates is one refetch now and one when the window ends', () => {
        vi.useFakeTimers();
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
        renderHook(
            () =>
                useStationChannel('production', [['orders']], true, undefined, {
                    minIntervalMs: 5000,
                }),
            { wrapper: wrapper(queryClient) },
        );
        const socket = FakeSocket.instances[0]!;
        socket.open();

        for (let i = 0; i < 10; i += 1) {
            socket.receive({ type: 'topic_update', topic: 'production', reason: 'units' });
        }
        expect(invalidate).toHaveBeenCalledTimes(1);

        vi.advanceTimersByTime(4999);
        expect(invalidate).toHaveBeenCalledTimes(1);
        vi.advanceTimersByTime(1);
        expect(invalidate).toHaveBeenCalledTimes(2);

        // A quiet window: the next update is answered at once again.
        vi.advanceTimersByTime(6000);
        socket.receive({ type: 'topic_update', topic: 'production', reason: 'units' });
        expect(invalidate).toHaveBeenCalledTimes(3);
    });

    it('an update for another topic is ignored', () => {
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
        renderChannel();
        const socket = FakeSocket.instances[0]!;
        socket.open();

        socket.receive({ type: 'topic_update', topic: 'station:test_1', reason: 'scan' });
        socket.receive({ type: 'topic_update', topic: 'production', reason: 'scan' });

        expect(invalidate).not.toHaveBeenCalled();
    });

    it('a new keys array does not reopen the connection, and its keys are the ones used', () => {
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
        const { rerender } = renderHook(
            ({ keys }: { keys: QueryKey[] }) => useStationChannel(STATION, keys, true),
            { wrapper: wrapper(queryClient), initialProps: { keys: [['station', 'a']] } },
        );

        // The caller passes a fresh array literal on every render.
        rerender({ keys: [['station', 'a']] });
        rerender({ keys: [['station', 'b']] });

        expect(FakeSocket.instances).toHaveLength(1);

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({ type: 'topic_update', topic: STATION, reason: 'binding' });

        expect(invalidate).toHaveBeenCalledWith({ queryKey: ['station', 'b'] });
    });

    it('a new topic reopens the connection on that topic', () => {
        const { rerender } = renderHook(
            ({ topic }: { topic: string }) => useStationChannel(topic, KEYS, true),
            { wrapper: wrapper(queryClient), initialProps: { topic: STATION } },
        );
        const first = FakeSocket.instances[0]!;

        rerender({ topic: 'station:weld_2' });

        expect(first.closed).toBe(true);
        const second = FakeSocket.instances[1]!;
        second.open();
        expect(second.frames()).toEqual([{ action: 'subscribe', topic: 'station:weld_2' }]);
    });

    it('answers a ping, because the server drops silent sockets after 60 s', () => {
        renderChannel();
        const socket = FakeSocket.instances[0]!;
        socket.open();

        socket.receive({ type: 'ping' });

        expect(socket.frames()).toContainEqual({ action: 'pong' });
    });

    it('hands the server build of «subscribed» and every ping to the update path («СК-21»)', () => {
        const seen = vi.spyOn(appUpdate, 'noteServerBuild');
        renderChannel();
        const socket = FakeSocket.instances[0]!;
        socket.open();

        socket.receive({ type: 'subscribed', topic: STATION, build_id: '1.02.11' });
        socket.receive({ type: 'ping', build_id: '1.02.12' });

        expect(seen.mock.calls).toEqual([['1.02.11'], ['1.02.12']]);
    });

    it('reconnects after 3 s minus the jitter and subscribes again', () => {
        vi.useFakeTimers();
        vi.spyOn(Math, 'random').mockReturnValue(0);
        const { result } = renderChannel();
        const first = FakeSocket.instances[0]!;
        first.open();
        first.receive({ type: 'subscribed', topic: STATION });
        expect(result.current).toBe(true);

        first.drop();
        expect(result.current).toBe(false);

        act(() => {
            vi.advanceTimersByTime(2_499);
        });
        expect(FakeSocket.instances).toHaveLength(1);
        act(() => {
            vi.advanceTimersByTime(1);
        });
        expect(FakeSocket.instances).toHaveLength(2);

        const second = FakeSocket.instances[1]!;
        second.open();
        expect(second.frames()).toEqual([{ action: 'subscribe', topic: STATION }]);
        expect(result.current).toBe(false);

        second.receive({ type: 'subscribed', topic: STATION });
        expect(result.current).toBe(true);
    });

    it('waits at most 3.5 s before reconnecting', () => {
        vi.useFakeTimers();
        vi.spyOn(Math, 'random').mockReturnValue(0.999_999);
        renderChannel();

        FakeSocket.instances[0]!.drop();
        act(() => {
            vi.advanceTimersByTime(3_499);
        });
        expect(FakeSocket.instances).toHaveLength(1);
        act(() => {
            vi.advanceTimersByTime(1);
        });
        expect(FakeSocket.instances).toHaveLength(2);
    });

    it('does not reconnect after a deliberate close', () => {
        vi.useFakeTimers();
        const { unmount } = renderChannel();
        const socket = FakeSocket.instances[0]!;

        unmount();
        act(() => {
            vi.advanceTimersByTime(30_000);
        });

        expect(socket.closed).toBe(true);
        expect(FakeSocket.instances).toHaveLength(1);
    });

    it('hands a passenger the frames it does not handle, and a send bound to the socket', () => {
        // «СК-9a»: the station's login code rides this socket.
        const seen: unknown[] = [];
        let send: ((payload: Record<string, unknown>) => void) | undefined;
        const onClose = vi.fn();
        renderHook(
            () =>
                useStationChannel(STATION, KEYS, true, {
                    onOpen: (s) => (send = s),
                    onMessage: (message) => seen.push(message),
                    onClose,
                }),
            { wrapper: wrapper(queryClient) },
        );
        const socket = FakeSocket.instances[0]!;
        socket.open();

        socket.receive({ type: 'ping' });
        socket.receive({ type: 'subscribed', topic: STATION });
        socket.receive({ type: 'new_table_qr', session_id: 'abc' });
        send?.({ action: 'get_table_qr' });

        expect(seen).toEqual([{ type: 'new_table_qr', session_id: 'abc' }]);
        expect(socket.frames().at(-1)).toEqual({ action: 'get_table_qr' });

        socket.drop();
        send?.({ action: 'get_table_qr' });
        expect(onClose).toHaveBeenCalledTimes(1);
        expect(
            socket.frames().filter((f) => JSON.stringify(f).includes('get_table_qr')),
        ).toHaveLength(1);
    });
});
