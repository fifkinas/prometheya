/**
 * The station page's beat on whatever it runs on («О-4b» door 2).
 *
 * The PC branch says which table the page shows and executes the one command
 * it can take, a move, exactly as a sticker does: the code into storage, then
 * the route. The tablet branch is `useTabletBeat`'s and must not change — its
 * own test file holds it; here only the split is checked.
 */

import { act, fireEvent, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/api/production.api', () => ({
    productionApi: {
        tabletBeat: vi.fn(),
        ackTabletCommand: vi.fn(),
        pcBeat: vi.fn(),
        pcBeatUnseated: vi.fn(),
        scan: vi.fn(),
    },
}));

// «СК-20»: jsdom has no IndexedDB; the outbox keeps its rows in a map here.
vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());

import { productionApi } from '@/api/production.api';
import * as idb from 'idb-keyval';

import {
    askPersistentStorage,
    DECLARE_MAX,
    flushOutbox,
    loadOutbox,
    OUTBOX_KEY,
    resetOutboxForTests,
} from './scanOutbox';
import { STATION_CODE_KEY, STATION_MOVED_OFF_KEY } from './stationHoming';
import {
    PC_BEAT_MS,
    PC_DEVICE_ID_KEY,
    pcDeviceId,
    stationBeatKind,
    useStationBeat,
} from './useStationBeat';

const TABLET_UA =
    'Mozilla/5.0 (Linux; Android 14; SM-X230 Build/UP1A.231005.007; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/129.0.6668.100 Safari/537.36';
const DESKTOP_UA =
    'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36';

function setUserAgent(ua: string): void {
    Object.defineProperty(navigator, 'userAgent', { value: ua, configurable: true });
}

function wrapper({ children }: { children: ReactNode }) {
    return (
        <MemoryRouter initialEntries={['/station/weld_1']}>
            <Routes>
                <Route path="/station/:code" element={children} />
            </Routes>
        </MemoryRouter>
    );
}

/** The hook, and where the page is now. */
function renderBeat(kind: 'tablet' | 'pc', code: string | null = 'weld_1') {
    return renderHook(
        () => {
            useStationBeat(kind, code, false);
            return useLocation().pathname;
        },
        { wrapper },
    );
}

async function settle(ms = 0): Promise<void> {
    await act(async () => {
        await vi.advanceTimersByTimeAsync(ms);
    });
}

beforeEach(() => {
    vi.useFakeTimers();
    vi.mocked(productionApi.pcBeat).mockResolvedValue({ command: null });
    vi.mocked(productionApi.pcBeatUnseated).mockResolvedValue({ command: null });
    vi.mocked(productionApi.tabletBeat).mockResolvedValue({ tablet_id: 7, commands: [] });
});

afterEach(() => {
    Reflect.deleteProperty(navigator, 'userAgent');
    localStorage.clear();
    vi.useRealTimers();
    vi.clearAllMocks();
    return resetOutboxForTests();
});

describe('stationBeatKind and pcDeviceId', () => {
    it('is a tablet in an Android browser and a PC in desktop Chromium', () => {
        setUserAgent(TABLET_UA);
        expect(stationBeatKind()).toBe('tablet');
        setUserAgent(DESKTOP_UA);
        expect(stationBeatKind()).toBe('pc');
    });

    it('mints the PC page id once and keeps it, with no colon in it', () => {
        const first = pcDeviceId();
        expect(first).toMatch(/^[0-9a-f]{32}$/);
        expect(localStorage.getItem(PC_DEVICE_ID_KEY)).toBe(first);
        expect(pcDeviceId()).toBe(first);
    });
});

describe('useStationBeat on a tablet («СК-38»)', () => {
    it('goes to the table a move names, keeps the code and notes the table it left', async () => {
        setUserAgent(TABLET_UA);
        vi.mocked(productionApi.ackTabletCommand).mockResolvedValue(undefined);
        vi.mocked(productionApi.tabletBeat).mockResolvedValueOnce({
            tablet_id: 7,
            commands: [{ id: 'c1', kind: 'move_table', to_code: 'sold_1' }],
            kiosk_id: 'abc123xyz',
        });
        const { result } = renderBeat('tablet');
        await settle();

        expect(result.current).toBe('/station/sold_1');
        expect(productionApi.ackTabletCommand).toHaveBeenCalledWith(
            'weld_1',
            'c1',
            expect.objectContaining({ status: 'done' }),
        );
        expect(localStorage.getItem(STATION_CODE_KEY)).toBe('sold_1');
        expect(localStorage.getItem(STATION_MOVED_OFF_KEY)).toBe('weld_1');
    });

    it('returns the kiosk identity its beat came under, for the corner of the screen', async () => {
        setUserAgent(TABLET_UA);
        vi.mocked(productionApi.tabletBeat).mockResolvedValue({
            tablet_id: 7,
            commands: [],
            kiosk_id: 'abc123xyz',
        });
        const { result } = renderHook(() => useStationBeat('tablet', 'weld_1', false), {
            wrapper,
        });
        await settle();

        expect(result.current).toBe('abc123xyz');
    });
});

describe('useStationBeat on a PC', () => {
    it('beats on load and every minute with its id and its table', async () => {
        setUserAgent(DESKTOP_UA);
        renderBeat('pc');
        await settle();
        expect(productionApi.pcBeat).toHaveBeenCalledTimes(1);
        expect(productionApi.pcBeat).toHaveBeenCalledWith('weld_1', {
            device_id: localStorage.getItem(PC_DEVICE_ID_KEY),
            touches: 0,
            // «СК-20»: nothing held, no scan answered yet.
            outbox: 0,
            clock_drift_seconds: 0,
        });

        await settle(PC_BEAT_MS);
        expect(productionApi.pcBeat).toHaveBeenCalledTimes(2);
        expect(productionApi.tabletBeat).not.toHaveBeenCalled();
    });

    it('carries the clicks since the last beat, and starts again from zero («Т-6a»)', async () => {
        setUserAgent(DESKTOP_UA);
        renderBeat('pc');
        await settle();

        fireEvent.pointerDown(document.body);
        fireEvent.pointerDown(document.body);
        fireEvent.pointerMove(document.body);
        fireEvent.keyDown(document.body, { key: '7' });
        await settle(PC_BEAT_MS);
        expect(productionApi.pcBeat).toHaveBeenLastCalledWith(
            'weld_1',
            expect.objectContaining({ touches: 2 }),
        );

        await settle(PC_BEAT_MS);
        expect(productionApi.pcBeat).toHaveBeenLastCalledWith(
            'weld_1',
            expect.objectContaining({ touches: 0 }),
        );
    });

    it('executes a move as a sticker does: the code kept, the page on the new table', async () => {
        setUserAgent(DESKTOP_UA);
        vi.mocked(productionApi.pcBeat)
            .mockResolvedValueOnce({ command: { move_to: 'sold_1' } })
            .mockResolvedValue({ command: null });
        const { result } = renderBeat('pc');
        await settle();

        expect(localStorage.getItem(STATION_CODE_KEY)).toBe('sold_1');
        expect(result.current).toBe('/station/sold_1');
    });

    it('keeps beating after a beat that failed', async () => {
        setUserAgent(DESKTOP_UA);
        vi.mocked(productionApi.pcBeat)
            .mockRejectedValueOnce(new Error('offline'))
            .mockResolvedValue({ command: null });
        const { result } = renderBeat('pc');
        await settle();
        await settle(PC_BEAT_MS);
        expect(productionApi.pcBeat).toHaveBeenCalledTimes(2);
        expect(result.current).toBe('/station/weld_1');
    });
});

describe('useStationBeat and the scan outbox («СК-20»)', () => {
    const held = (serial: string) => ({
        client_id: `id-${serial}`,
        serial,
        workplace_code: 'weld_1',
        kind: 'scan',
        source: 'station',
        scanned_at: '2026-10-31T11:02:00.000Z',
        enqueued_at: '2026-10-31T11:02:01.000Z',
        attempts: 1,
        next_try_at: 0,
        last_error: null,
    });

    it('says how many scans the page holds, and is the beat the flush sends first', async () => {
        const store = (idb as unknown as { _store: Map<string, unknown> })._store;
        store.set(OUTBOX_KEY, [held('0000000017'), held('0000000025')]);
        await loadOutbox();
        setUserAgent(DESKTOP_UA);
        // The load's beat is not answered: the server is down.
        vi.mocked(productionApi.pcBeat).mockRejectedValueOnce(new Error('down'));
        renderBeat('pc');
        await settle();
        expect(productionApi.pcBeat).toHaveBeenLastCalledWith('weld_1', {
            device_id: localStorage.getItem(PC_DEVICE_ID_KEY),
            touches: 0,
            outbox: 2,
            clock_drift_seconds: 0,
            outbox_ids: ['id-0000000017', 'id-0000000025'],
        });

        await act(async () => {
            await flushOutbox();
        });
        // The flush beat before it sent anything.
        expect(productionApi.pcBeat).toHaveBeenCalledTimes(2);
    });

    it('lists the held scans by id, oldest first, and leaves the field out once nothing is held', async () => {
        const store = (idb as unknown as { _store: Map<string, unknown> })._store;
        store.set(OUTBOX_KEY, [held('0000000033'), held('0000000017')]);
        await loadOutbox();
        setUserAgent(DESKTOP_UA);
        renderBeat('pc');
        await settle();
        const first = vi.mocked(productionApi.pcBeat).mock.lastCall?.[1];
        expect(first?.outbox_ids).toEqual(['id-0000000033', 'id-0000000017']);

        // The server takes both: the outbox is empty, and so is the beat.
        vi.mocked(productionApi.scan).mockResolvedValue({} as never);
        await act(async () => {
            await flushOutbox();
        });
        await settle(PC_BEAT_MS);
        const last = vi.mocked(productionApi.pcBeat).mock.lastCall?.[1];
        expect(last?.outbox).toBe(0);
        expect(last).not.toHaveProperty('outbox_ids');
    });

    it("names at most the server's 500 held ids however many it holds, and counts them all («СК-56»)", async () => {
        const store = (idb as unknown as { _store: Map<string, unknown> })._store;
        store.set(
            OUTBOX_KEY,
            Array.from({ length: 1_200 }, (_, i) => held(String(i).padStart(10, '0'))),
        );
        await loadOutbox();
        setUserAgent(DESKTOP_UA);
        renderBeat('pc');
        await settle();

        const body = vi.mocked(productionApi.pcBeat).mock.lastCall?.[1];
        expect(body?.outbox).toBe(1_200);
        expect(body?.outbox_ids).toHaveLength(DECLARE_MAX);
        expect(body?.outbox_ids?.[0]).toBe('id-0000000000');
    });

    it("says the browser's answer on keeping its storage once the station asked (P-236a D3)", async () => {
        const persisted = vi.fn(() => Promise.resolve(false));
        const persist = vi.fn(() => Promise.resolve(true));
        Object.defineProperty(navigator, 'storage', {
            value: { persist, persisted },
            configurable: true,
        });
        persisted.mockResolvedValueOnce(false).mockResolvedValue(true);
        try {
            await askPersistentStorage();
            setUserAgent(DESKTOP_UA);
            renderBeat('pc');
            await settle();

            expect(persist).toHaveBeenCalledOnce();
            expect(productionApi.pcBeat).toHaveBeenLastCalledWith(
                'weld_1',
                expect.objectContaining({ storage_persisted: true }),
            );
        } finally {
            Reflect.deleteProperty(navigator, 'storage');
        }
    });
});

describe('useStationBeat on a PC that knows no table yet («О-4c»)', () => {
    it('beats to the route with no code, on load and every minute', async () => {
        setUserAgent(DESKTOP_UA);
        renderBeat('pc', null);
        await settle();
        expect(productionApi.pcBeatUnseated).toHaveBeenCalledWith({
            device_id: localStorage.getItem(PC_DEVICE_ID_KEY),
            touches: 0,
        });
        await settle(PC_BEAT_MS);
        expect(productionApi.pcBeatUnseated).toHaveBeenCalledTimes(2);
        expect(productionApi.pcBeat).not.toHaveBeenCalled();
    });

    it('takes a move as its first seat: the code kept, the page on that table', async () => {
        setUserAgent(DESKTOP_UA);
        vi.mocked(productionApi.pcBeatUnseated).mockResolvedValueOnce({
            command: { move_to: 'sold_1' },
        });
        const { result } = renderBeat('pc', null);
        await settle();

        expect(localStorage.getItem(STATION_CODE_KEY)).toBe('sold_1');
        expect(result.current).toBe('/station/sold_1');
    });

    it('never beats from a tablet with no table', async () => {
        setUserAgent(TABLET_UA);
        renderBeat('tablet', null);
        await settle(PC_BEAT_MS);
        expect(productionApi.pcBeatUnseated).not.toHaveBeenCalled();
        expect(productionApi.tabletBeat).not.toHaveBeenCalled();
    });
});

describe('useStationBeat on a tablet', () => {
    it('beats as a tablet and never as a page', async () => {
        setUserAgent(TABLET_UA);
        renderBeat('tablet');
        await settle();
        expect(productionApi.tabletBeat).toHaveBeenCalledTimes(1);
        expect(productionApi.pcBeat).not.toHaveBeenCalled();
    });

    it('never beats as a page from a tablet, whatever it is asked', async () => {
        setUserAgent(TABLET_UA);
        renderBeat('pc');
        await settle();
        expect(productionApi.pcBeat).not.toHaveBeenCalled();
        expect(productionApi.tabletBeat).not.toHaveBeenCalled();
    });
});
