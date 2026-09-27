import type { ReactNode } from 'react';
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { useDashboardChannel } from './useDashboardChannel';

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
}

function wrapper(client: QueryClient) {
    return ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
}

let queryClient: QueryClient;

beforeEach(() => {
    FakeSocket.instances = [];
    vi.stubGlobal('WebSocket', FakeSocket);
    queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
});

afterEach(() => {
    vi.unstubAllGlobals();
    queryClient.clear();
});

describe('useDashboardChannel', () => {
    it('does not open a socket until signed in', () => {
        renderHook(() => useDashboardChannel(['director'], false), {
            wrapper: wrapper(queryClient),
        });
        expect(FakeSocket.instances).toHaveLength(0);
    });

    it('subscribes as soon as the connection opens', () => {
        renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0]!;
        socket.open();

        expect(JSON.parse(socket.sent[0]!)).toEqual({ action: 'subscribe_dashboard' });
    });

    it('answers a ping, because the server drops silent sockets after 60 s', () => {
        renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({ type: 'ping' });

        expect(socket.sent.map((s) => JSON.parse(s))).toContainEqual({ action: 'pong' });
    });

    it('invalidates exactly the key it was given when a signal arrives', () => {
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');

        renderHook(() => useDashboardChannel(['director', 'dashboard', '2026-08-07'], true), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({ type: 'dashboard_update', reason: 'attendance' });

        expect(invalidate).toHaveBeenCalledWith({
            queryKey: ['director', 'dashboard', '2026-08-07'],
        });
    });

    it('with a reason, refetches only on the updates that name it', () => {
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');

        renderHook(() => useDashboardChannel(['staff', 'printers', 'devices'], true, 'devices'), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0]!;
        socket.open();
        // A working day's attendance pushes must not refetch forty PCs.
        socket.receive({ type: 'dashboard_update', reason: 'attendance' });
        socket.receive({ type: 'dashboard_update' });
        expect(invalidate).not.toHaveBeenCalled();

        socket.receive({ type: 'dashboard_update', reason: 'devices' });
        expect(invalidate).toHaveBeenCalledTimes(1);
        expect(invalidate).toHaveBeenCalledWith({ queryKey: ['staff', 'printers', 'devices'] });
    });

    it('counts the channel as live only after the subscription is confirmed', () => {
        const { result } = renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        expect(result.current).toBe(false);

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({ type: 'subscribed', topic: 'dashboard' });

        expect(result.current).toBe(true);
    });

    it('a refused subscription does not break the screen, the channel is just not live', () => {
        const { result } = renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({ type: 'subscribe_error', message: 'Потрібен вхід керівника.' });

        // Do not throw and do not take the application down: the fallback poll
        // every two minutes will refresh the data anyway, just more slowly.
        expect(result.current).toBe(false);
    });

    it('survives garbage in place of JSON', () => {
        renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0]!;
        socket.open();

        expect(() => act(() => socket.onmessage?.({ data: 'не json' }))).not.toThrow();
    });

    it('a new key value does not reopen the connection', () => {
        const { rerender } = renderHook(
            ({ key }: { key: string[] }) => useDashboardChannel(key, true),
            { wrapper: wrapper(queryClient), initialProps: { key: ['director', 'a'] } },
        );

        // The caller passes a fresh array literal on every render. If the key were
        // in the effect's dependencies, the socket would reconnect continuously.
        rerender({ key: ['director', 'b'] });
        rerender({ key: ['director', 'c'] });

        expect(FakeSocket.instances).toHaveLength(1);
    });

    it('after the key changes, a signal invalidates the NEW key', () => {
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');

        const { rerender } = renderHook(
            ({ key }: { key: string[] }) => useDashboardChannel(key, true),
            { wrapper: wrapper(queryClient), initialProps: { key: ['director', 'вчора'] } },
        );

        rerender({ key: ['director', 'сьогодні'] });

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({ type: 'dashboard_update', reason: 'attendance' });

        expect(invalidate).toHaveBeenCalledWith({ queryKey: ['director', 'сьогодні'] });
    });

    it('closes the socket on unmount', () => {
        const { unmount } = renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0]!;
        unmount();

        expect(socket.closed).toBe(true);
    });

    it('does not reconnect after a deliberate close', () => {
        vi.useFakeTimers();
        const { unmount } = renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        unmount();
        act(() => {
            vi.advanceTimersByTime(30_000);
        });

        expect(FakeSocket.instances).toHaveLength(1);
        vi.useRealTimers();
    });
});
