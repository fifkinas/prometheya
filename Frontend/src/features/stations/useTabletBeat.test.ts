import { act, fireEvent, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/api/production.api', () => ({
    productionApi: { tabletBeat: vi.fn(), ackTabletCommand: vi.fn() },
}));

import { productionApi } from '@/api/production.api';

import { BROWSER_CANNOT_REBOOT } from './tabletShell';
import {
    DEVICE_ID_KEY,
    TABLET_BEAT_MS,
    modelFromUserAgent,
    readTablet,
    runTabletCommand,
    tabletDeviceId,
    useTabletBeat,
} from './useTabletBeat';

/** The pilot's tablet: Chrome's WebView inside Fully on a Galaxy Tab A11+. */
const TABLET_UA =
    'Mozilla/5.0 (Linux; Android 14; SM-X230 Build/UP1A.231005.007; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/129.0.6668.100 Safari/537.36';
/** A station PC: the same page in desktop Chromium. */
const DESKTOP_UA =
    'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36';
const FULLY_ID = 'a1b2c3d4e5f60718';

function setUserAgent(ua: string): void {
    Object.defineProperty(navigator, 'userAgent', { value: ua, configurable: true });
}

function setFully(bridge: Record<string, unknown>): void {
    (window as unknown as { fully?: unknown }).fully = bridge;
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

/** A wedge scanner's burst, typed at once and ended by Enter. */
function typeBurst(text: string): void {
    const press = (key: string) =>
        document.body.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
    for (const key of text) press(key);
    press('Enter');
}

function setBrowserBattery(level: number, charging: boolean): void {
    Object.defineProperty(navigator, 'getBattery', {
        value: () => Promise.resolve({ level, charging }),
        configurable: true,
    });
}

beforeEach(() => {
    vi.mocked(productionApi.tabletBeat).mockResolvedValue({ tablet_id: 7, commands: [] });
    vi.mocked(productionApi.ackTabletCommand).mockResolvedValue(undefined);
});

afterEach(() => {
    Reflect.deleteProperty(navigator, 'userAgent');
    Reflect.deleteProperty(navigator, 'getBattery');
    Reflect.deleteProperty(window, 'fully');
    Reflect.deleteProperty(window, 'PrometheyaKiosk');
    localStorage.clear();
    vi.useRealTimers();
    vi.clearAllMocks();
});

describe('modelFromUserAgent', () => {
    it('reads the model an Android browser puts in its user agent', () => {
        expect(modelFromUserAgent(TABLET_UA)).toBe('SM-X230');
    });

    it('says nothing rather than «K» from a reduced user agent, or anything from a desktop', () => {
        expect(
            modelFromUserAgent(
                'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 Chrome/129 Safari/537.36',
            ),
        ).toBeNull();
        expect(modelFromUserAgent(DESKTOP_UA)).toBeNull();
    });
});

describe('tabletDeviceId', () => {
    it('takes Fully’s own device id and stores nothing', () => {
        setFully({ getDeviceId: () => FULLY_ID });
        expect(tabletDeviceId()).toBe(FULLY_ID);
        expect(localStorage.getItem(DEVICE_ID_KEY)).toBeNull();
    });

    it('outside Fully makes one id and keeps it across loads', () => {
        const first = tabletDeviceId();
        expect(first).toMatch(/^[0-9a-f]{32}$/);
        expect(tabletDeviceId()).toBe(first);
        expect(localStorage.getItem(DEVICE_ID_KEY)).toBe(first);
    });

    it('does not trust a Fully id that is not one', () => {
        setFully({ getDeviceId: () => 'x' });
        expect(tabletDeviceId()).toMatch(/^[0-9a-f]{32}$/);
    });
});

describe('readTablet', () => {
    it('in Fully reads the charge, the cable and the version from Fully', async () => {
        setUserAgent(TABLET_UA);
        setFully({
            getDeviceId: () => FULLY_ID,
            getBatteryLevel: () => 82.4,
            isPlugged: () => true,
            getFullyVersion: () => '1.56',
        });
        expect(await readTablet()).toEqual({
            device_id: FULLY_ID,
            model: 'SM-X230',
            app: 'Fully 1.56',
            battery: 82,
            plugged: true,
            screen_on: null,
            dark_proven: false,
        });
    });

    it('in a plain browser reads the browser’s own battery', async () => {
        setUserAgent(TABLET_UA);
        setBrowserBattery(0.34, false);
        expect(await readTablet()).toMatchObject({ app: 'браузер', battery: 34, plugged: false });
    });

    it('sends a field it cannot read empty, never a guess', async () => {
        setUserAgent(TABLET_UA);
        setFully({
            getDeviceId: () => FULLY_ID,
            getBatteryLevel: () => {
                throw new Error('no');
            },
        });
        expect(await readTablet()).toMatchObject({ app: 'Fully', battery: null, plugged: null });
    });
});

describe('runTabletCommand', () => {
    it('answers a move first, then carries it out («СК-38»)', async () => {
        const order: string[] = [];
        vi.mocked(productionApi.ackTabletCommand).mockImplementation(() => {
            order.push('answer');
            return Promise.resolve();
        });

        await runTabletCommand(
            '1_1',
            FULLY_ID,
            { id: 'c9', kind: 'move_table', to_code: '2_2' },
            (toCode) => order.push(`go ${toCode}`),
        );

        expect(order).toEqual(['answer', 'go 2_2']);
        expect(productionApi.ackTabletCommand).toHaveBeenCalledWith('1_1', 'c9', {
            device_id: FULLY_ID,
            status: 'done',
        });
    });

    it('still moves when the answer did not reach the server', async () => {
        vi.mocked(productionApi.ackTabletCommand).mockRejectedValue(new Error('offline'));
        const go = vi.fn();

        await runTabletCommand(
            null,
            FULLY_ID,
            { id: 'c10', kind: 'move_table', to_code: '2_2' },
            go,
        );

        expect(go).toHaveBeenCalledWith('2_2');
    });

    it('answers before it reloads: the reload ends the page', async () => {
        const order: string[] = [];
        vi.mocked(productionApi.ackTabletCommand).mockImplementation(() => {
            order.push('answer');
            return Promise.resolve();
        });
        setFully({ loadStartUrl: () => order.push('reload') });

        await runTabletCommand('1_1', FULLY_ID, { id: 'c1', kind: 'reload_page' }, vi.fn());

        expect(productionApi.ackTabletCommand).toHaveBeenCalledWith('1_1', 'c1', {
            device_id: FULLY_ID,
            status: 'done',
        });
        expect(order).toEqual(['answer', 'reload']);
    });

    it('answers before it reboots', async () => {
        const order: string[] = [];
        vi.mocked(productionApi.ackTabletCommand).mockImplementation(() => {
            order.push('answer');
            return Promise.resolve();
        });
        setFully({ rebootDevice: () => order.push('reboot') });

        await runTabletCommand('1_1', FULLY_ID, { id: 'c2', kind: 'reboot_tablet' }, vi.fn());

        expect(order).toEqual(['answer', 'reboot']);
    });

    it('refuses a reboot in a bare browser with the reason', async () => {
        await runTabletCommand('1_1', FULLY_ID, { id: 'c3', kind: 'reboot_tablet' }, vi.fn());
        expect(productionApi.ackTabletCommand).toHaveBeenCalledWith('1_1', 'c3', {
            device_id: FULLY_ID,
            status: 'failed',
            error: BROWSER_CANNOT_REBOOT,
        });
    });

    it('reloads even when the answer could not be sent', async () => {
        vi.mocked(productionApi.ackTabletCommand).mockRejectedValue(new Error('offline'));
        const loadStartUrl = vi.fn();
        setFully({ loadStartUrl });

        await runTabletCommand('1_1', FULLY_ID, { id: 'c4', kind: 'reload_page' }, vi.fn());

        expect(loadStartUrl).toHaveBeenCalledTimes(1);
    });
});

describe('useTabletBeat', () => {
    it('never beats from a station PC', async () => {
        setUserAgent(DESKTOP_UA);
        renderHook(() => useTabletBeat('1_1', false));
        await act(async () => {});
        expect(productionApi.tabletBeat).not.toHaveBeenCalled();
    });

    it('beats at once on a tablet, then every minute', async () => {
        vi.useFakeTimers();
        setUserAgent(TABLET_UA);
        renderHook(() => useTabletBeat('1_1', false));

        await act(async () => {
            await vi.advanceTimersByTimeAsync(0);
        });
        expect(productionApi.tabletBeat).toHaveBeenCalledTimes(1);
        expect(productionApi.tabletBeat).toHaveBeenCalledWith(
            '1_1',
            expect.objectContaining({ model: 'SM-X230', app: 'браузер' }),
        );

        await act(async () => {
            await vi.advanceTimersByTimeAsync(TABLET_BEAT_MS);
        });
        expect(productionApi.tabletBeat).toHaveBeenCalledTimes(2);
    });

    it('carries the access point and the battery word of our shell («Т-17a»)', async () => {
        const ap = { state: 'ok', via: 'callback', id: '9c:53:22:0a:1b:2c', age: 4 };
        setShellInfo({ device_id: 'f'.repeat(32), battery_status: 'not_charging', ap });
        renderHook(() => useTabletBeat('1_1', false));
        await waitFor(() =>
            expect(productionApi.tabletBeat).toHaveBeenCalledWith(
                '1_1',
                expect.objectContaining({ battery_status: 'not_charging', ap }),
            ),
        );
    });

    it('acts on a command from the answer once, however often it comes back', async () => {
        setUserAgent(TABLET_UA);
        const loadStartUrl = vi.fn();
        setFully({ getDeviceId: () => FULLY_ID, loadStartUrl });
        vi.mocked(productionApi.tabletBeat).mockResolvedValue({
            tablet_id: 7,
            commands: [{ id: 'c1', kind: 'reload_page' }],
        });

        const { rerender } = renderHook(({ waiting }) => useTabletBeat('1_1', waiting), {
            initialProps: { waiting: false },
        });
        await waitFor(() => expect(loadStartUrl).toHaveBeenCalledTimes(1));
        expect(productionApi.ackTabletCommand).toHaveBeenCalledWith('1_1', 'c1', {
            device_id: FULLY_ID,
            status: 'done',
        });

        rerender({ waiting: true });
        await waitFor(() => expect(productionApi.tabletBeat).toHaveBeenCalledTimes(2));
        await act(async () => {});
        expect(loadStartUrl).toHaveBeenCalledTimes(1);
    });

    it('sends what the scanner typed with the next beat («СК-3»)', async () => {
        vi.useFakeTimers();
        setUserAgent(TABLET_UA);
        renderHook(() => useTabletBeat('1_1', false));
        await act(async () => {
            await vi.advanceTimersByTimeAsync(0);
        });
        expect(productionApi.tabletBeat).toHaveBeenLastCalledWith(
            '1_1',
            expect.objectContaining({ bursts: [] }),
        );

        typeBurst('0000000017');
        await act(async () => {
            await vi.advanceTimersByTimeAsync(TABLET_BEAT_MS);
        });
        expect(productionApi.tabletBeat).toHaveBeenLastCalledWith(
            '1_1',
            expect.objectContaining({
                bursts: [expect.objectContaining({ len: 10, shape: 'serial' })],
            }),
        );
    });

    it('hands the bursts of a beat that failed to the next one', async () => {
        vi.useFakeTimers();
        setUserAgent(TABLET_UA);
        vi.mocked(productionApi.tabletBeat)
            .mockResolvedValueOnce({ tablet_id: 7, commands: [] })
            .mockRejectedValueOnce(new Error('offline'));
        renderHook(() => useTabletBeat('1_1', false));
        await act(async () => {
            await vi.advanceTimersByTimeAsync(0);
        });

        typeBurst('0000000017');
        await act(async () => {
            await vi.advanceTimersByTimeAsync(TABLET_BEAT_MS);
        });
        await act(async () => {
            await vi.advanceTimersByTimeAsync(TABLET_BEAT_MS);
        });
        expect(productionApi.tabletBeat).toHaveBeenCalledTimes(3);
        expect(productionApi.tabletBeat).toHaveBeenLastCalledWith(
            '1_1',
            expect.objectContaining({
                bursts: [expect.objectContaining({ len: 10, shape: 'serial' })],
            }),
        );
    });

    it('carries the touches since the last beat and never hands a lost beat its touches («Т-6a»)', async () => {
        vi.useFakeTimers();
        setUserAgent(TABLET_UA);
        vi.mocked(productionApi.tabletBeat)
            .mockResolvedValueOnce({ tablet_id: 7, commands: [] })
            .mockRejectedValueOnce(new Error('offline'))
            .mockResolvedValue({ tablet_id: 7, commands: [] });
        renderHook(() => useTabletBeat('1_1', false));
        await act(async () => {
            await vi.advanceTimersByTimeAsync(0);
        });
        expect(productionApi.tabletBeat).toHaveBeenLastCalledWith(
            '1_1',
            expect.objectContaining({ touches: 0 }),
        );

        fireEvent.pointerDown(document.body);
        fireEvent.pointerDown(document.body);
        fireEvent.pointerDown(document.body);
        fireEvent.pointerMove(document.body);
        await act(async () => {
            await vi.advanceTimersByTimeAsync(TABLET_BEAT_MS);
        });
        expect(productionApi.tabletBeat).toHaveBeenLastCalledWith(
            '1_1',
            expect.objectContaining({ touches: 3 }),
        );

        fireEvent.pointerDown(document.body);
        await act(async () => {
            await vi.advanceTimersByTimeAsync(TABLET_BEAT_MS);
        });
        expect(productionApi.tabletBeat).toHaveBeenCalledTimes(3);
        expect(productionApi.tabletBeat).toHaveBeenLastCalledWith(
            '1_1',
            expect.objectContaining({ touches: 1 }),
        );
    });

    it('hands the answer’s screens plan to the carrier («Т-13b»)', async () => {
        setUserAgent(TABLET_UA);
        const turnScreenOn = vi.fn();
        setFully({ getDeviceId: () => FULLY_ID, getScreenOn: () => false, turnScreenOn });
        vi.mocked(productionApi.tabletBeat).mockResolvedValue({
            tablet_id: 7,
            commands: [],
            screen: {
                want: 'on',
                until: '2026-11-18T19:00:00+02:00',
                by_schedule: true,
                on_at: '07:00',
                off_at: '19:00',
                weekdays: 63,
                server_now: '2026-11-18T07:00:05+02:00',
                manual: null,
            },
        });

        renderHook(() => useTabletBeat('1_1', false));
        await waitFor(() => expect(turnScreenOn).toHaveBeenCalledTimes(1));
        expect(productionApi.tabletBeat).toHaveBeenCalledWith(
            '1_1',
            expect.objectContaining({ app: 'Fully', screen_on: false }),
        );
    });

    it('beats at once when the screens plan’s mark changes, not on the first one', async () => {
        setUserAgent(TABLET_UA);
        const { rerender } = renderHook(
            ({ mark }) => useTabletBeat('1_1', false, true, undefined, mark),
            { initialProps: { mark: 'a' } },
        );
        await waitFor(() => expect(productionApi.tabletBeat).toHaveBeenCalledTimes(1));

        rerender({ mark: 'a' });
        await act(async () => {});
        expect(productionApi.tabletBeat).toHaveBeenCalledTimes(1);

        rerender({ mark: 'b' });
        await waitFor(() => expect(productionApi.tabletBeat).toHaveBeenCalledTimes(2));
    });

    it('beats at once when the station view says a command waits', async () => {
        setUserAgent(TABLET_UA);
        const { rerender } = renderHook(({ waiting }) => useTabletBeat('1_1', waiting), {
            initialProps: { waiting: false },
        });
        await waitFor(() => expect(productionApi.tabletBeat).toHaveBeenCalledTimes(1));

        rerender({ waiting: true });
        await waitFor(() => expect(productionApi.tabletBeat).toHaveBeenCalledTimes(2));
    });
});
