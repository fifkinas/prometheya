import { fireEvent } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/api/production.api', () => ({
    productionApi: { tabletBeat: vi.fn(), ackTabletCommand: vi.fn() },
}));

import { productionApi, type ScreenPlan } from '@/api/production.api';

import {
    BROWSER_CANNOT_REBOOT,
    DARK_PROOF_BEATS,
    DARK_PROOF_KEY,
    NOT_DEVICE_OWNER,
    REBOOT_TOO_SOON,
    WAKE_HOLD_MS,
    fullyMayDarken,
    fullyProven,
    resetActivity,
    runsOnTablet,
    tabletCarrier,
} from './tabletShell';
import { runTabletCommand } from './useTabletBeat';

/**
 * The three carriers of the station page on a table tablet («Т-13b», «Т-14»):
 * our shell through its message bridge, Fully Kiosk by P-143a to the letter,
 * and a bare browser that never touches the screen.
 */

const TABLET_UA =
    'Mozilla/5.0 (Linux; Android 14; SM-X230 Build/UP1A.231005.007; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/129.0.6668.100 Safari/537.36';
const SHELL_ID = '0123456789abcdef0123456789abcdef';
const FULLY_ID = 'a1b2c3d4e5f60718';

type Answer = { ok: true; value?: unknown } | { ok: false; error: string };
type Handler = (args: Record<string, unknown>) => Answer | null;

/** A shell that answers each call by its handler; a call with no handler is never answered. */
function fakeShell(handlers: Record<string, Handler>) {
    const calls: { call: string; args: Record<string, unknown> }[] = [];
    const port = {
        onmessage: null as ((event: { data: unknown }) => void) | null,
        postMessage(text: string) {
            const message = JSON.parse(text) as {
                id: string;
                call: string;
                args: Record<string, unknown>;
            };
            calls.push({ call: message.call, args: message.args });
            const answer = handlers[message.call]?.(message.args);
            if (answer) {
                queueMicrotask(() =>
                    port.onmessage?.({ data: JSON.stringify({ id: message.id, ...answer }) }),
                );
            }
        },
    };
    (window as unknown as { PrometheyaKiosk?: unknown }).PrometheyaKiosk = port;
    return calls;
}

const SHELL_INFO = {
    carrier: 'shell',
    app: 'Прометея 1.0.0',
    device_id: SHELL_ID,
    model: 'SM-X200',
    charge: 71.6,
    cable: true,
    screen: { on: false, want: 'off', until: null },
    screen_lock: 'cleared',
    screen_lock_cleared_at: 1_763_380_320_000,
};

function plan(over: Partial<ScreenPlan> = {}): ScreenPlan {
    return {
        want: 'off',
        until: '2026-11-19T07:00:00+02:00',
        by_schedule: true,
        on_at: '07:00',
        off_at: '19:00',
        weekdays: 63,
        server_now: '2026-11-18T19:30:00+02:00',
        manual: null,
        ...over,
    };
}

function setFully(bridge: Record<string, unknown>): void {
    (window as unknown as { fully?: unknown }).fully = bridge;
}

beforeEach(() => {
    resetActivity(0);
    vi.mocked(productionApi.ackTabletCommand).mockResolvedValue(undefined);
});

afterEach(() => {
    Reflect.deleteProperty(window, 'PrometheyaKiosk');
    Reflect.deleteProperty(window, 'fully');
    Reflect.deleteProperty(navigator, 'userAgent');
    Reflect.deleteProperty(navigator, 'getBattery');
    localStorage.clear();
    vi.useRealTimers();
    vi.clearAllMocks();
});

describe('our shell', () => {
    it('says hello on the first read, then asks for info, and sends «alive» with each', async () => {
        const calls = fakeShell({
            hello: () => ({ ok: true, value: SHELL_INFO }),
            info: () => ({ ok: true, value: SHELL_INFO }),
            alive: () => ({ ok: true, value: null }),
        });
        const carrier = tabletCarrier();
        expect(carrier.kind).toBe('shell');
        expect(runsOnTablet()).toBe(true);

        const first = await carrier.read();
        await tabletCarrier().read();

        expect(calls.map((c) => c.call)).toEqual(['hello', 'alive', 'info', 'alive']);
        expect(first).toEqual({
            device_id: SHELL_ID,
            model: 'SM-X200',
            app: 'Прометея 1.0.0',
            battery: 72,
            plugged: true,
            screen_on: false,
            screen_lock: 'cleared',
            screen_lock_cleared_at: 1_763_380_320_000,
        });
    });

    it('hands every plan and the orders mark to the bridge, and nothing when there is neither', () => {
        const calls = fakeShell({ setScreenPlan: () => ({ ok: true, value: {} }) });
        const carrier = tabletCarrier();

        carrier.follow(plan(), 'mark-1');
        carrier.follow(null, null);

        expect(calls).toEqual([
            { call: 'setScreenPlan', args: { screen: plan(), shell_mark: 'mark-1' } },
        ]);
    });

    it('a reboot within ten minutes is refused with the reason, and the page answers «failed»', async () => {
        fakeShell({ reboot: () => ({ ok: false, error: 'too_soon' }) });

        await runTabletCommand('1_1', SHELL_ID, { id: 'c5', kind: 'reboot_tablet' }, vi.fn());

        expect(productionApi.ackTabletCommand).toHaveBeenCalledWith('1_1', 'c5', {
            device_id: SHELL_ID,
            status: 'failed',
            error: REBOOT_TOO_SOON,
        });
    });

    it('a shell that is not the device owner says so', async () => {
        fakeShell({ reboot: () => ({ ok: false, error: 'not_device_owner' }) });
        expect(await tabletCarrier().reboot()).toEqual({ ok: false, error: NOT_DEVICE_OWNER });
    });

    it('a reboot the shell accepted is answered «done»: the shell reboots by itself', async () => {
        const calls = fakeShell({ reboot: () => ({ ok: true, value: null }) });

        await runTabletCommand('1_1', SHELL_ID, { id: 'c6', kind: 'reboot_tablet' }, vi.fn());

        expect(calls.map((c) => c.call)).toEqual(['reboot']);
        expect(productionApi.ackTabletCommand).toHaveBeenCalledWith('1_1', 'c6', {
            device_id: SHELL_ID,
            status: 'done',
        });
    });

    it('a silent bridge gives an empty reading, never a guess, and keeps its own id', async () => {
        vi.useFakeTimers();
        fakeShell({});
        const reading = tabletCarrier().read();
        await vi.advanceTimersByTimeAsync(5_000);

        expect(await reading).toMatchObject({
            model: null,
            app: 'Прометея',
            battery: null,
            plugged: null,
            screen_on: null,
            screen_lock: null,
        });
        expect((await reading).device_id).toMatch(/^[0-9a-f]{32}$/);
    });
});

describe('Fully (P-143a)', () => {
    it('reads its version and its screen, and counts the beats it sends in the dark', async () => {
        Object.defineProperty(navigator, 'userAgent', { value: TABLET_UA, configurable: true });
        setFully({
            getDeviceId: () => FULLY_ID,
            getBatteryLevel: () => 55,
            isPlugged: () => true,
            getFullyVersion: () => '1.61',
            getScreenOn: () => false,
        });
        const carrier = tabletCarrier();
        expect(carrier.kind).toBe('fully');

        expect(await carrier.read()).toEqual({
            device_id: FULLY_ID,
            model: 'SM-X230',
            app: 'Fully 1.61',
            battery: 55,
            plugged: true,
            screen_on: false,
        });
        expect(fullyProven()).toBe(false);
        await carrier.read();
        await carrier.read();
        expect(localStorage.getItem(DARK_PROOF_KEY)).toBe(String(DARK_PROOF_BEATS));
        expect(fullyProven()).toBe(true);
    });

    it('a lit beat before the proof starts the count again', async () => {
        let lit = false;
        setFully({ getScreenOn: () => lit });
        const carrier = tabletCarrier();
        await carrier.read();
        await carrier.read();
        lit = true;
        await carrier.read();
        expect(localStorage.getItem(DARK_PROOF_KEY)).toBe('0');
    });

    it('unproven, it darkens in the evening and on a manual «off», never in the morning', () => {
        // 06:30 and 19:30 in Kyiv on Wednesday 18.11.2026 (UTC+2).
        const morning = new Date('2026-11-18T04:30:00Z');
        const evening = new Date('2026-11-18T17:30:00Z');

        expect(fullyMayDarken(plan(), false, morning)).toBe(false);
        expect(fullyMayDarken(plan(), false, evening)).toBe(true);
        expect(fullyMayDarken(plan({ manual: 'off' }), false, morning)).toBe(true);
        expect(fullyMayDarken(plan(), true, morning)).toBe(true);
        expect(fullyMayDarken(plan({ want: 'on' }), true, evening)).toBe(false);
    });

    it('a touch keeps the screen lit for thirty minutes (P-143 D5)', () => {
        const evening = new Date('2026-11-18T17:30:00Z');
        resetActivity(evening.getTime() - WAKE_HOLD_MS + 60_000);
        expect(fullyMayDarken(plan({ manual: 'off' }), true, evening)).toBe(false);
        resetActivity(evening.getTime() - WAKE_HOLD_MS - 1);
        expect(fullyMayDarken(plan({ manual: 'off' }), true, evening)).toBe(true);
    });

    it('follows the plan: lights a dark screen, darkens on a manual «off» with keep-alive', () => {
        let lit = false;
        const turnScreenOn = vi.fn(() => {
            lit = true;
        });
        const turnScreenOff = vi.fn(() => {
            lit = false;
        });
        setFully({ getScreenOn: () => lit, turnScreenOn, turnScreenOff });
        const carrier = tabletCarrier();

        carrier.follow(plan({ want: 'on' }), null);
        expect(turnScreenOn).toHaveBeenCalledTimes(1);

        carrier.follow(plan({ manual: 'off' }), null);
        expect(turnScreenOff).toHaveBeenCalledWith(true);
    });

    it('does not darken right after somebody touched the page', () => {
        const turnScreenOff = vi.fn();
        setFully({ getScreenOn: () => true, turnScreenOff });
        const carrier = tabletCarrier();
        fireEvent.pointerDown(document.body);

        carrier.follow(plan({ manual: 'off' }), null);
        expect(turnScreenOff).not.toHaveBeenCalled();
    });

    it('answers a reboot first, then hands it to Fully', async () => {
        const order: string[] = [];
        vi.mocked(productionApi.ackTabletCommand).mockImplementation(() => {
            order.push('answer');
            return Promise.resolve();
        });
        setFully({ rebootDevice: () => order.push('reboot') });

        await runTabletCommand('1_1', FULLY_ID, { id: 'c7', kind: 'reboot_tablet' }, vi.fn());

        expect(order).toEqual(['answer', 'reboot']);
    });
});

describe('a bare browser', () => {
    it('reads the browser’s battery, never touches the screen and cannot reboot', async () => {
        Object.defineProperty(navigator, 'userAgent', { value: TABLET_UA, configurable: true });
        Object.defineProperty(navigator, 'getBattery', {
            value: () => Promise.resolve({ level: 0.4, charging: true }),
            configurable: true,
        });
        const carrier = tabletCarrier();
        expect(carrier.kind).toBe('browser');

        expect(await carrier.read()).toMatchObject({
            app: 'браузер',
            battery: 40,
            plugged: true,
            screen_on: null,
        });
        expect(() => carrier.follow(plan({ manual: 'off' }), 'mark')).not.toThrow();
        expect(await carrier.reboot()).toEqual({ ok: false, error: BROWSER_CANNOT_REBOOT });
    });
});
