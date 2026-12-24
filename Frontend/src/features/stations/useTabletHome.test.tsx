/**
 * The tablet on the bare `/station` over time («СК-38»): it keeps beating while
 * unbound, so the office sees it and a move can reach it, and a Wi-Fi blip does
 * not walk it to a table the storage happens to remember. What it shows on a
 * first answer is `StationApp.test.tsx`'s business.
 */

import { act, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/api/production.api', () => ({
    productionApi: { tabletHomeBeat: vi.fn(), ackTabletCommand: vi.fn() },
}));

import { productionApi } from '@/api/production.api';

import { STATION_CODE_KEY, STATION_MOVED_OFF_KEY } from './stationHoming';
import { TABLET_BEAT_MS } from './useTabletBeat';
import { unboundTabletText, useTabletHome } from './useTabletHome';

const UNBOUND = {
    tablet_id: 7,
    name: 'SM-X230',
    commands: [],
    bound: null,
    kiosk_id: 'abc123xyz',
};

function wrapper({ children }: { children: ReactNode }) {
    return (
        <MemoryRouter initialEntries={['/station']}>
            <Routes>
                <Route path="/station" element={children} />
                <Route path="/station/:code" element={children} />
            </Routes>
        </MemoryRouter>
    );
}

function renderHome() {
    return renderHook(() => ({ ...useTabletHome(), path: useLocation().pathname }), { wrapper });
}

async function settle(ms = 0): Promise<void> {
    await act(async () => {
        await vi.advanceTimersByTimeAsync(ms);
    });
}

/** Our shell, answering every call with the same `info`. */
function setShellInfo(info: Record<string, unknown>): void {
    const port = {
        onmessage: null as ((event: { data: unknown }) => void) | null,
        postMessage(text: string) {
            const { id } = JSON.parse(text) as { id: string };
            queueMicrotask(() =>
                port.onmessage?.({ data: JSON.stringify({ id, ok: true, value: info }) }),
            );
        },
    };
    (window as unknown as { PrometheyaKiosk?: unknown }).PrometheyaKiosk = port;
}

beforeEach(() => {
    vi.useFakeTimers();
    vi.mocked(productionApi.tabletHomeBeat).mockResolvedValue(UNBOUND);
    vi.mocked(productionApi.ackTabletCommand).mockResolvedValue(undefined);
});

afterEach(() => {
    Reflect.deleteProperty(window, 'PrometheyaKiosk');
    localStorage.clear();
    vi.useRealTimers();
    vi.clearAllMocks();
});

describe('useTabletHome', () => {
    it('words the unbound tablet the way the owner decided', () => {
        expect(unboundTabletText('Планшет № 4')).toBe(
            'Планшет «Планшет № 4» ще не закріплений за столом - закріпіть його на «Пристрої → Планшети»',
        );
    });

    it('keeps beating every minute while it has no table', async () => {
        const { result } = renderHome();
        await settle();
        expect(result.current.home).toEqual({
            state: 'unbound',
            name: 'SM-X230',
            kioskId: 'abc123xyz',
        });
        expect(productionApi.tabletHomeBeat).toHaveBeenCalledTimes(1);

        await settle(TABLET_BEAT_MS);
        await settle(TABLET_BEAT_MS);
        expect(productionApi.tabletHomeBeat).toHaveBeenCalledTimes(3);
    });

    it('the beat of an unbound tablet carries the access point and the battery word («Т-17a»)', async () => {
        const ap = { state: 'ok', via: 'read', id: '9c:53:22:0a:1b:2c', age: 0 };
        setShellInfo({ device_id: 'f'.repeat(32), battery_status: 'charging', ap });
        renderHome();
        await settle();
        expect(productionApi.tabletHomeBeat).toHaveBeenCalledWith(
            expect.objectContaining({ battery_status: 'charging', ap }),
        );
    });

    it('a move lands within one beat, and leaves no table behind to return to', async () => {
        const { result } = renderHome();
        await settle();
        vi.mocked(productionApi.tabletHomeBeat).mockResolvedValueOnce({
            ...UNBOUND,
            commands: [{ id: 'c1', kind: 'move_table', to_code: 'w1_0' }],
        });

        await settle(TABLET_BEAT_MS);

        expect(result.current.path).toBe('/station/w1_0');
        expect(localStorage.getItem(STATION_CODE_KEY)).toBe('w1_0');
        expect(localStorage.getItem(STATION_MOVED_OFF_KEY)).toBeNull();
    });

    it('a move wins over the table the cookie named on the same beat', async () => {
        vi.mocked(productionApi.tabletHomeBeat).mockResolvedValueOnce({
            ...UNBOUND,
            bound: 'a1_0',
            commands: [{ id: 'c1', kind: 'move_table', to_code: 'w1_0' }],
        });
        const { result } = renderHome();
        await settle();

        expect(result.current.path).toBe('/station/w1_0');
    });

    it('a lost beat after an answer keeps the screen and does not walk to the storage', async () => {
        localStorage.setItem(STATION_CODE_KEY, 'old_1');
        const { result } = renderHome();
        await settle();
        vi.mocked(productionApi.tabletHomeBeat).mockRejectedValueOnce(new TypeError('offline'));

        await settle(TABLET_BEAT_MS);

        expect(result.current.path).toBe('/station');
        expect(result.current.home.state).toBe('unbound');
    });
});
