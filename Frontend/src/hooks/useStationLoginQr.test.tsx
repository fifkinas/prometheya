import type { ReactNode } from 'react';
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { useStationChannel } from './useStationChannel';
import { SIGNED_IN_STRIP_MS, TABLE_QR_REFRESH_MS, useStationLoginQr } from './useStationLoginQr';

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

    /** The code frames the station sent; the channel's own subscribe is left out. */
    qrFrames(): unknown[] {
        return this.sent
            .map((s) => JSON.parse(s) as { action?: string })
            .filter((frame) => frame.action === 'get_table_qr' || frame.action === 'get_qr');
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
            const qr = useStationLoginQr('weld_1', onLocked);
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

const GET_TABLE_QR = { action: 'get_table_qr', workplace_code: 'weld_1' };

function tableCode(sessionId: string, refreshMs = 30_000) {
    return {
        type: 'new_table_qr',
        session_id: sessionId,
        workplace_code: 'weld_1',
        ttl: 60,
        refresh_ms: refreshMs,
    };
}

describe('useStationLoginQr', () => {
    it("asks for its table's code as soon as the station socket opens, never the kiosk's", () => {
        const { result } = renderStation();
        const socket = FakeSocket.instances[0]!;
        expect(socket.qrFrames()).toEqual([]);

        socket.open();
        expect(socket.qrFrames()).toEqual([GET_TABLE_QR]);

        socket.receive(tableCode('abc'));
        expect(result.current.sessionId).toBe('abc');
    });

    it('redraws the code every TABLE_QR_REFRESH_MS, below its 60 s life', () => {
        expect(TABLE_QR_REFRESH_MS).toBeLessThan(60_000);
        renderStation();
        const socket = FakeSocket.instances[0]!;
        socket.open();

        act(() => {
            vi.advanceTimersByTime(TABLE_QR_REFRESH_MS - 1);
        });
        expect(socket.qrFrames()).toHaveLength(1);
        act(() => {
            vi.advanceTimersByTime(1);
        });
        expect(socket.qrFrames()).toHaveLength(2);
        act(() => {
            vi.advanceTimersByTime(TABLE_QR_REFRESH_MS);
        });
        expect(socket.qrFrames()).toHaveLength(3);
    });

    it("follows the redraw the server names, and ignores one past the code's life", () => {
        renderStation();
        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive(tableCode('a', 20_000));

        // The first timer was armed before the frame named 20 s.
        act(() => {
            vi.advanceTimersByTime(TABLE_QR_REFRESH_MS);
        });
        expect(socket.qrFrames()).toHaveLength(2);
        act(() => {
            vi.advanceTimersByTime(20_000);
        });
        expect(socket.qrFrames()).toHaveLength(3);

        socket.receive(tableCode('b', 600_000));
        act(() => {
            vi.advanceTimersByTime(20_000);
        });
        expect(socket.qrFrames()).toHaveLength(4);
    });

    it('draws the next code the moment a phone claims the one on screen', () => {
        renderStation();
        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive(tableCode('abc'));

        socket.receive({ type: 'qr_claimed', session_id: 'older' });
        expect(socket.qrFrames()).toHaveLength(1);

        socket.receive({ type: 'qr_claimed', session_id: 'abc' });
        expect(socket.qrFrames()).toHaveLength(2);
    });

    it('says who sat down for six seconds and draws the next code at once', () => {
        const { result } = renderStation();
        const socket = FakeSocket.instances[0]!;
        socket.open();
        act(() => {
            vi.advanceTimersByTime(10_000);
        });

        socket.receive({
            type: 'auth_success',
            worker_full_name: 'Коваленко Олег',
            seated: true,
            workplace_code: 'weld_1',
        });

        expect(socket.qrFrames()).toHaveLength(2);
        expect(result.current.signedIn).toEqual({ name: 'Коваленко Олег', seated: true });
        act(() => {
            vi.advanceTimersByTime(SIGNED_IN_STRIP_MS);
        });
        expect(result.current.signedIn).toBeNull();
        // The fresh code lives its whole interval: no extra frame at the old
        // 30 s mark, 20 s after it was drawn.
        act(() => {
            vi.advanceTimersByTime(TABLE_QR_REFRESH_MS - SIGNED_IN_STRIP_MS - 1);
        });
        expect(socket.qrFrames()).toHaveLength(2);
    });

    it("shows the server's sentence when it will not draw this table's code, and keeps asking", () => {
        const { result } = renderStation();
        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive(tableCode('abc'));

        const sentence = "Цей пристрій прив'язаний до іншого стола — оновіть сторінку";
        socket.receive({ type: 'table_qr_error', message: sentence });
        expect(result.current.error).toBe(sentence);
        expect(result.current.sessionId).toBeNull();

        act(() => {
            vi.advanceTimersByTime(TABLE_QR_REFRESH_MS);
        });
        expect(socket.qrFrames()).toHaveLength(2);
        socket.receive(tableCode('next'));
        expect(result.current.error).toBeNull();
        expect(result.current.sessionId).toBe('next');
    });

    it('asks again on every reconnect and drops the code of the socket that died', () => {
        const { result } = renderStation();
        const first = FakeSocket.instances[0]!;
        first.open();
        first.receive(tableCode('old'));

        first.drop();
        expect(result.current.sessionId).toBeNull();
        // Nothing is sent into a closed socket while it waits to reconnect.
        act(() => {
            vi.advanceTimersByTime(TABLE_QR_REFRESH_MS);
        });
        expect(first.qrFrames()).toHaveLength(1);

        const second = FakeSocket.instances[1]!;
        second.open();
        expect(second.qrFrames()).toEqual([GET_TABLE_QR]);
    });

    it('stops asking and tells the page when the kiosk is refused', () => {
        const onLocked = vi.fn();
        const { result } = renderStation(onLocked);
        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive(tableCode('abc'));

        socket.receive({ type: 'kiosk_locked' });

        expect(result.current.locked).toBe(true);
        expect(result.current.sessionId).toBeNull();
        expect(onLocked).toHaveBeenCalledTimes(1);
        act(() => {
            vi.advanceTimersByTime(TABLE_QR_REFRESH_MS * 2);
        });
        expect(socket.qrFrames()).toHaveLength(1);
    });

    it("ignores frames that are not its own, the wall kiosk's login code among them", () => {
        const { result } = renderStation();
        const socket = FakeSocket.instances[0]!;
        socket.open();

        socket.receive({ type: 'print_success' });
        socket.receive({ type: 'new_table_qr' });
        socket.receive({ type: 'new_qr', session_id: 'kiosk' });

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
            vi.advanceTimersByTime(TABLE_QR_REFRESH_MS * 2);
        });

        expect(socket.qrFrames()).toHaveLength(1);
    });
});
