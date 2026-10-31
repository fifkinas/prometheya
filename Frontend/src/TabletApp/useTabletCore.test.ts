/**
 * The kiosk's core: the QR pairing machine on the WebSocket, and the offline
 * shift queue.
 *
 * The pairing flow is the plant's front door — a worker scans the code on the
 * wall tablet, the server pushes auth_success back over the same socket, and
 * printing rides that socket too. The offline queue is what feeds payroll
 * when the network drops mid-shift. Neither had a test.
 */

import { act } from 'react';
import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as idb from 'idb-keyval';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import type { SyncShiftPayload } from '@/types';

import { useTabletCore } from './useTabletCore';

vi.mock('idb-keyval', () => {
    const store = new Map<string, unknown>();
    return {
        get: vi.fn((key: string) => Promise.resolve(store.get(key))),
        set: vi.fn((key: string, value: unknown) => {
            store.set(key, value);
            return Promise.resolve();
        }),
        _store: store,
    };
});

const idbStore = (idb as unknown as { _store: Map<string, unknown> })._store;

/** A minimal WebSocket the test can drive; readyState matters because the
 *  hook refuses to send into a socket that is not OPEN. */
class FakeSocket {
    static instances: FakeSocket[] = [];
    static OPEN = 1;

    url: string;
    sent: string[] = [];
    readyState = 0;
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
        this.readyState = 3;
        this.onclose?.();
    }

    // Test helpers
    open() {
        this.readyState = FakeSocket.OPEN;
        act(() => this.onopen?.());
    }

    receive(message: unknown) {
        act(() => this.onmessage?.({ data: JSON.stringify(message) }));
    }

    sentActions(): string[] {
        return this.sent.map((s) => (JSON.parse(s) as { action: string }).action);
    }
}

beforeEach(() => {
    FakeSocket.instances = [];
    vi.stubGlobal('WebSocket', FakeSocket);
    window.localStorage.clear();
    idbStore.clear();
    vi.mocked(idb.get).mockClear();
    vi.mocked(idb.set).mockClear();
});

describe('QR pairing over the WebSocket', () => {
    it('asks for a QR as soon as the socket opens, and shows the session it gets', () => {
        const { result } = renderHook(() => useTabletCore());

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({ type: 'new_qr', session_id: 'sess-42' });

        expect(socket.sentActions()).toContain('get_qr');
        expect(result.current.state.wsSessionId).toBe('sess-42');
    });

    it('answers a ping so the server does not drop the socket', () => {
        renderHook(() => useTabletCore());

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({ type: 'ping' });

        expect(socket.sentActions()).toContain('pong');
    });

    it('refreshes the QR before the server-side session dies (120 s TTL)', () => {
        vi.useFakeTimers();
        try {
            renderHook(() => useTabletCore());
            const socket = FakeSocket.instances[0]!;
            socket.open();

            const before = socket.sentActions().filter((a) => a === 'get_qr').length;
            act(() => {
                vi.advanceTimersByTime(119_000);
            });
            const after = socket.sentActions().filter((a) => a === 'get_qr').length;

            // If this fails, the wall tablet shows dead codes and workers are
            // turned away at the door (invariant: QR_REFRESH_MS < session TTL).
            expect(after).toBeGreaterThan(before);
        } finally {
            vi.useRealTimers();
        }
    });

    it('auth_success unlocks the screen and the counter continues from today', () => {
        const { result } = renderHook(() => useTabletCore());

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({
            type: 'auth_success',
            worker_id: 'W007',
            worker_full_name: 'Тест Зварник',
            print_token: 'grant-1',
            today_prints: { welder: 3 },
        });

        expect(result.current.state.currentStep).toBe('ROLE_SELECT');
        expect(result.current.state.workerFullName).toBe('Тест Зварник');

        // Picking a role continues numbering from what was already printed
        // today — a failed print may skip numbers but must never repeat them.
        act(() => result.current.actions.setRole('welder'));
        expect(result.current.state.startFrom).toBe('4');
    });

    it('a post that names the series opens the kiosk on the run length', () => {
        const { result } = renderHook(() => useTabletCore());

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({
            type: 'auth_success',
            worker_id: 'W007',
            worker_full_name: 'Тест Зварник',
            print_token: 'grant-1',
            today_prints: { welder: 3 },
            print_role: 'welder',
        });

        expect(result.current.state.currentStep).toBe('AMOUNT_INPUT');
        expect(result.current.state.role).toBe('welder');
        expect(result.current.state.suggestedRole).toBe('welder');
        // Skipping the picker must not skip the numbering it carried: the
        // fourth label of the day starts at four, not at one.
        expect(result.current.state.startFrom).toBe('4');
    });

    it('a post that names no series still asks, and says so', () => {
        const { result } = renderHook(() => useTabletCore());

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({
            type: 'auth_success',
            worker_id: 'W009',
            worker_full_name: 'Тест Пакувальник',
            print_token: 'grant-2',
            today_prints: {},
            print_role: null,
        });

        expect(result.current.state.currentStep).toBe('ROLE_SELECT');
        expect(result.current.state.role).toBeNull();
        expect(result.current.state.suggestedRole).toBeNull();
    });

    it('a series the printer does not accept is not taken from the frame', () => {
        const { result } = renderHook(() => useTabletCore());

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({
            type: 'auth_success',
            worker_id: 'W010',
            worker_full_name: 'Тест',
            print_token: 'grant-3',
            today_prints: {},
            print_role: 'packer',
        });

        expect(result.current.state.currentStep).toBe('ROLE_SELECT');
        expect(result.current.state.role).toBeNull();
    });

    it('printing goes over the socket and carries the print grant', () => {
        const { result } = renderHook(() => useTabletCore());

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({
            type: 'auth_success',
            worker_id: 'W007',
            worker_full_name: 'Тест',
            print_token: 'grant-1',
            today_prints: {},
        });
        act(() => result.current.actions.setRole('welder'));
        act(() => result.current.actions.handlePrint());

        const printMsg = socket.sent
            .map((s) => JSON.parse(s) as Record<string, unknown>)
            .find((m) => m.action === 'print');
        expect(printMsg).toMatchObject({
            worker_id: 'W007',
            role: 'welder',
            print_token: 'grant-1',
            start_from: 1,
        });
    });

    it('a print error shows the reason, then hands the kiosk back', () => {
        vi.useFakeTimers();
        try {
            const { result } = renderHook(() => useTabletCore());
            const socket = FakeSocket.instances[0]!;
            socket.open();

            socket.receive({ type: 'print_error', message: 'Замин паперу' });
            expect(result.current.state.currentStep).toBe('RESULT');
            expect(result.current.state.statusMessage).toContain('Замин паперу');

            act(() => {
                vi.advanceTimersByTime(5_000);
            });
            expect(result.current.state.currentStep).toBe('QR_SCAN');
        } finally {
            vi.useRealTimers();
        }
    });

    it('reconnects a few seconds after the socket drops', () => {
        vi.useFakeTimers();
        try {
            renderHook(() => useTabletCore());
            const socket = FakeSocket.instances[0]!;
            socket.open();

            act(() => socket.close());
            act(() => {
                vi.advanceTimersByTime(3_000);
            });

            expect(FakeSocket.instances).toHaveLength(2);
        } finally {
            vi.useRealTimers();
        }
    });
});

describe('kiosk password', () => {
    it('a refused QR request puts the whole screen behind the password', () => {
        const { result } = renderHook(() => useTabletCore());

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({ type: 'kiosk_locked' });

        expect(result.current.state.currentStep).toBe('KIOSK_LOCKED');
    });

    it('the lock is never restored from localStorage', () => {
        // Only the server knows whether this device still holds a kiosk
        // cookie, and it says so on the next connection. Restoring the lock
        // would park an unlocked tablet on the password screen with nothing
        // able to move it off.
        window.localStorage.setItem('tablet_currentStep', JSON.stringify('KIOSK_LOCKED'));

        const { result } = renderHook(() => useTabletCore());

        expect(result.current.state.currentStep).toBe('QR_SCAN');
    });

    it('a locked kiosk is not reset by the inactivity timer', () => {
        vi.useFakeTimers();
        try {
            const { result } = renderHook(() => useTabletCore());
            FakeSocket.instances[0]!.open();
            FakeSocket.instances[0]!.receive({ type: 'kiosk_locked' });

            act(() => {
                vi.advanceTimersByTime(6 * 60 * 1000);
            });

            expect(result.current.state.currentStep).toBe('KIOSK_LOCKED');
        } finally {
            vi.useRealTimers();
        }
    });

    it('a correct password opens a NEW socket, because the cookie rides the handshake', async () => {
        const unlock = vi.spyOn(authApi, 'unlockKiosk').mockResolvedValue({ status: 'success' });
        const { result } = renderHook(() => useTabletCore());

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({ type: 'kiosk_locked' });

        await act(() => result.current.actions.unlockKiosk('correct-horse'));

        // «СК-28»: the wall tablet stands at no table, so its cookie is unbound.
        expect(unlock).toHaveBeenCalledWith('correct-horse');
        expect(unlock.mock.calls[0]).toHaveLength(1);
        expect(result.current.state.currentStep).toBe('QR_SCAN');
        // Reusing the open socket would keep asking with the server's old
        // answer — it read the cookie once, before the password existed.
        expect(FakeSocket.instances).toHaveLength(2);
        FakeSocket.instances[1]!.open();
        expect(FakeSocket.instances[1]!.sentActions()).toContain('get_qr');
    });

    it('a wrong password leaves the kiosk locked and the socket alone', async () => {
        vi.spyOn(authApi, 'unlockKiosk').mockRejectedValue(
            new ApiError(401, { detail: 'Невірний пароль планшета' }),
        );
        const { result } = renderHook(() => useTabletCore());

        const socket = FakeSocket.instances[0]!;
        socket.open();
        socket.receive({ type: 'kiosk_locked' });

        await expect(result.current.actions.unlockKiosk('guess')).rejects.toThrow(
            'Невірний пароль планшета',
        );

        expect(result.current.state.currentStep).toBe('KIOSK_LOCKED');
        expect(FakeSocket.instances).toHaveLength(1);
    });
});

describe('offline shift queue', () => {
    const report = (date: string): SyncShiftPayload => ({
        shift_date: date,
        foreman_code: 'F-1',
        attendances: [],
        work_logs: [],
    });

    it('delivers queued reports on mount and empties the queue', async () => {
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        const sync = vi.spyOn(foremanApi, 'syncShift').mockResolvedValue({ status: 'success' });

        renderHook(() => useTabletCore());

        await vi.waitFor(() => {
            expect(sync).toHaveBeenCalledTimes(1);
            expect(idbStore.get('pending_shifts')).toEqual([]);
        });
    });

    it('keeps a refused report in the queue instead of discarding it', async () => {
        // The queue is attendance and output — what payroll is built from. A
        // 409 that will fail forever still must not silently vanish.
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        const sync = vi
            .spyOn(foremanApi, 'syncShift')
            .mockRejectedValue(new ApiError(409, { detail: 'Зміну вже експортовано' }));

        renderHook(() => useTabletCore());

        await vi.waitFor(() => {
            expect(sync).toHaveBeenCalledTimes(1);
            expect(vi.mocked(idb.set)).toHaveBeenCalledWith('pending_shifts', [
                report('2026-08-10'),
            ]);
        });
    });

    it('overlapping sync triggers do not double-submit a report', async () => {
        // Mount, the 30 s interval and the `online` listener share one queue;
        // without the in-flight guard a slow request meant the same shift
        // report was posted twice and the queue rewrite raced itself.
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        let release!: () => void;
        const gate = new Promise<void>((resolve) => (release = resolve));
        const sync = vi.spyOn(foremanApi, 'syncShift').mockImplementation(async () => {
            await gate;
            return { status: 'success' };
        });

        renderHook(() => useTabletCore());
        await vi.waitFor(() => expect(sync).toHaveBeenCalledTimes(1));

        act(() => {
            window.dispatchEvent(new Event('online'));
        });
        release();

        await vi.waitFor(() => expect(idbStore.get('pending_shifts')).toEqual([]));
        expect(sync).toHaveBeenCalledTimes(1);
    });

    it('one refused report does not block the ones behind it', async () => {
        idbStore.set('pending_shifts', [report('2026-08-09'), report('2026-08-10')]);
        const sync = vi
            .spyOn(foremanApi, 'syncShift')
            .mockRejectedValueOnce(new ApiError(403, { detail: 'Чужа зміна' }))
            .mockResolvedValueOnce({ status: 'success' });

        renderHook(() => useTabletCore());

        await vi.waitFor(() => {
            expect(sync).toHaveBeenCalledTimes(2);
            expect(idbStore.get('pending_shifts')).toEqual([report('2026-08-09')]);
        });
    });
});
