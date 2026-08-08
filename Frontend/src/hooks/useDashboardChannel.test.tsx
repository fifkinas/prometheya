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
    it('не відкриває сокет, доки не ввійшли', () => {
        renderHook(() => useDashboardChannel(['director'], false), {
            wrapper: wrapper(queryClient),
        });
        expect(FakeSocket.instances).toHaveLength(0);
    });

    it('підписується одразу після відкриття з’єднання', () => {
        renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0];
        socket.open();

        expect(JSON.parse(socket.sent[0])).toEqual({ action: 'subscribe_dashboard' });
    });

    it('відповідає на ping, бо мовчазні сокети сервер розриває через 60 с', () => {
        renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0];
        socket.open();
        socket.receive({ type: 'ping' });

        expect(socket.sent.map((s) => JSON.parse(s))).toContainEqual({ action: 'pong' });
    });

    it('скидає кеш саме за переданим ключем, коли прийшов сигнал', () => {
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');

        renderHook(() => useDashboardChannel(['director', 'dashboard', '2026-08-07'], true), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0];
        socket.open();
        socket.receive({ type: 'dashboard_update', reason: 'attendance' });

        expect(invalidate).toHaveBeenCalledWith({
            queryKey: ['director', 'dashboard', '2026-08-07'],
        });
    });

    it('вважає канал живим лише після підтвердження підписки', () => {
        const { result } = renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        expect(result.current).toBe(false);

        const socket = FakeSocket.instances[0];
        socket.open();
        socket.receive({ type: 'subscribed', topic: 'dashboard' });

        expect(result.current).toBe(true);
    });

    it('відмова в підписці не ламає екран — просто канал не живий', () => {
        const { result } = renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0];
        socket.open();
        socket.receive({ type: 'subscribe_error', message: 'Потрібен вхід керівника.' });

        // Do not throw and do not take the application down: the fallback poll
        // every two minutes will refresh the data anyway, just more slowly.
        expect(result.current).toBe(false);
    });

    it('переживає сміття замість JSON', () => {
        renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0];
        socket.open();

        expect(() => act(() => socket.onmessage?.({ data: 'не json' }))).not.toThrow();
    });

    it('нове значення ключа не перевідкриває з’єднання', () => {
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

    it('після зміни ключа сигнал скидає ВЖЕ НОВИЙ ключ', () => {
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');

        const { rerender } = renderHook(
            ({ key }: { key: string[] }) => useDashboardChannel(key, true),
            { wrapper: wrapper(queryClient), initialProps: { key: ['director', 'вчора'] } },
        );

        rerender({ key: ['director', 'сьогодні'] });

        const socket = FakeSocket.instances[0];
        socket.open();
        socket.receive({ type: 'dashboard_update', reason: 'attendance' });

        expect(invalidate).toHaveBeenCalledWith({ queryKey: ['director', 'сьогодні'] });
    });

    it('закриває сокет при розмонтуванні', () => {
        const { unmount } = renderHook(() => useDashboardChannel(['director'], true), {
            wrapper: wrapper(queryClient),
        });

        const socket = FakeSocket.instances[0];
        unmount();

        expect(socket.closed).toBe(true);
    });

    it('не перепідключається після навмисного закриття', () => {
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
