import type { ReactNode } from 'react';
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { useStationChannel } from './useStationChannel';
import { QR_REFRESH_MS, SIGNED_IN_STRIP_MS, useStationLoginQr } from './useStationLoginQr';

/** A minimal WebSocket that a test can drive (the channel test's own shape). */
class FakeSocket {
    static instances: FakeSocket[] = [];

    sent: string[] = [];
    onopen: (() => void) | null = null;
    onmessage: ((e: { data: string }) => void) | null = null;
    onclose: (() => void) | null = null;
    onerror: (() => void) | null = null;

    constructor() {
        FakeSocket.instances.push(this);
    }

    send(payload: string) {
        this.sent.push(payload);
    }

    close() {
        this.onclose?.();
    }

    open() {
        act(() => this.onopen?.());
    }

    receive(message: unknown) {
        act(() => this.onmessage?.({ data: JSON.stringify(message) }));
    }

    drop() {
        act(() => this.onclose?.());
    }

    /** The frames the login code sent; the channel's own subscribe is left out. */
    qrFrames(): unknown[] {
        return this.sent
            .map((s) => JSON.parse(s) as { action?: string })
            .filter((frame) => frame.action === 'get_qr');
    }
}

let queryClient: QueryClient;

beforeEach(() => {
    vi.useFakeTimers();
    FakeSocket.instances = [];
    vi.stubGlobal('WebSocket', FakeSocket);
    queryClient = new QueryClient();
});

afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    queryClient.clear();
});

function renderStation(onLocked?: () => void) {
    return renderHook(
        () => {
            const qr = useStationLoginQr(onLocked);
            useStationChannel('station:weld_1', [], true, qr.listener);
            return qr;
        },
        {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
            ),
        },
    );
}

const GET_QR = { action: 'get_qr' };

describe('useStationLoginQr', () => {
    it('asks for a code as soon as the station socket opens', () => {
        const { result } = renderStation();
        const socket = FakeSocket.instances[0]!;
        expect(socket.qrFrames()).toEqual([]);

        socket.open();
        expect(socket.qrFrames()).toEqual([GET_QR]);

        socket.receive({ type: 'new_qr', session_id: 'abc' });
        expect(result.current.sessionId).toBe('abc');
    });

    it('redraws the code every QR_REFRESH_MS', () => {
        renderStation();
        const socket = FakeSocket.instances[0]!;
        socket.open();

        act(() => {
            vi.advanceTimersByTime(QR_REFRESH_MS - 1);
        });
        expect(socket.qrFrames()).toHaveLength(1);
        act(() => {
            vi.advanceTimersByTime(1);
        });
        expect(socket.qrFrames()).toHaveLength(2);
        act(() => {
            vi.advanceTimersByTime(QR_REFRESH_MS);
        });
        expect(socket.qrFrames()).toHaveLength(3);
    });

    it('replaces a spent code at once and says who signed in for six seconds', () => {
        const { result } = renderStation();
        const socket = FakeSocket.instances[0]!;
        socket.open();
        act(() => {
            vi.advanceTimersByTime(30_000);
        });

        socket.receive({ type: 'auth_success', worker_full_name: 'Коваленко Олег' });

        expect(socket.qrFrames()).toHaveLength(2);
        expect(result.current.signedIn).toEqual({ name: 'Коваленко Олег' });
        act(() => {
            vi.advanceTimersByTime(SIGNED_IN_STRIP_MS);
        });
        expect(result.current.signedIn).toBeNull();
        // The fresh code lives its whole interval: no extra frame at the old
        // 90 s mark, 60 s after it was drawn.
        act(() => {
            vi.advanceTimersByTime(QR_REFRESH_MS - SIGNED_IN_STRIP_MS - 1);
        });
        expect(socket.qrFrames()).toHaveLength(2);
    });

    it('asks again on every reconnect and drops the code of the socket that died', () => {
        const { result } = renderStation();
        const first = FakeSocket.instances[0]!;
        first.open();
        first.receive({ type: 'new_qr', session_id: 'old' });

        first.drop();
        expect(result.current.sessionId).toBeNull();
        // Nothing is sent into a closed socket while it waits to reconnect.
        act(() => {
            vi.advanceTimersByTime(QR_REFRESH_MS);
        });
        expect(first.qrFrames()).toHaveLength(1);

        const second = FakeSocket.instances[1]!;
        second.open();
        expect(second.qrFrames()).toEqual([GET_QR]);
    });

    it('stops asking and tells the page when the kiosk is refused', () => {
        const onLocked = vi.fn();
        const { result } = renderStation(onLocked);
        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({ type: 'new_qr', session_id: 'abc' });

        socket.receive({ type: 'kiosk_locked' });

        expect(result.current.locked).toBe(true);
        expect(result.current.sessionId).toBeNull();
        expect(onLocked).toHaveBeenCalledTimes(1);
        act(() => {
            vi.advanceTimersByTime(QR_REFRESH_MS * 2);
        });
        expect(socket.qrFrames()).toHaveLength(1);
    });

    it('ignores frames that are not its own', () => {
        const { result } = renderStation();
        const socket = FakeSocket.instances[0]!;
        socket.open();

        socket.receive({ type: 'print_success' });
        socket.receive({ type: 'new_qr' });

        expect(result.current.sessionId).toBeNull();
        expect(result.current.signedIn).toBeNull();
        expect(result.current.locked).toBe(false);
    });

    it('stops its timer when the station leaves the screen', () => {
        const { unmount } = renderStation();
        const socket = FakeSocket.instances[0]!;
        socket.open();

        unmount();
        act(() => {
            vi.advanceTimersByTime(QR_REFRESH_MS * 2);
        });

        expect(socket.qrFrames()).toHaveLength(1);
    });
});
