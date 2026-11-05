import { useEffect, useRef, useState } from 'react';

import { productionApi, type TabletBeatBody, type TabletCommand } from '@/api/production.api';

import { noteBeatAnswered, setOutboxBeat } from './scanOutbox';
import { startTouchCounter, takeTouches } from './touchCounter';
import { putBackBursts, startWedgeMeter, takeBursts } from './wedgeMeter';

/**
 * The table tablet's heartbeat («Т-2b»): the station page tells the server
 * what it runs on, once a minute, and takes the command «Пристрої» left for it.
 *
 * Only on a tablet. The station PCs run the same page in desktop Chromium and
 * are already on «Пристрої» through their agent; a tablet beat from them would
 * be a second row for one machine — they beat as pages instead
 * (`useStationBeat`, «О-4b»). A tablet is a page inside Fully Kiosk, or any
 * Android browser.
 *
 * What it reads, in order of trust: Fully Kiosk's JavaScript interface when
 * the page runs in Fully (its device id, charge, cable, version); the
 * browser's own battery read otherwise; and the model from the user agent,
 * which Android browsers fill with it. A field it cannot read is sent empty —
 * the panel says «невідомо», never a guess.
 *
 * The command arrives in the beat's answer, not on the socket: the socket's
 * pushes are coalesced and keep only the last reason, so a command there could
 * be overwritten by the next scan. The station view carries
 * `tablet_command_waiting`, and the page — which refetches that view on every
 * push of its topic — beats at once when it turns true.
 *
 * The beat also carries what the scanner typed since the previous one
 * (`wedgeMeter.ts`, «СК-3»): the pilot's measure of the wedge through Android.
 * A beat that does not reach the server hands those bursts back to the next.
 * And it carries the touches since the previous one (`touchCounter.ts`,
 * «Т-6a») — those are not handed back.
 *
 * «СК-20»: the tablet's beat is the one the scan outbox sends before every
 * flush (`setOutboxBeat`) — the server believes a queued scan's time only
 * inside a break in contact that a beat has closed.
 *
 * «СК-38»: the third command, the move. The beat that brought it has already
 * re-minted the kiosk cookie for the new table, so the page answers, then
 * navigates through `onMove`. The hook returns the kiosk identity the beat came
 * under, printed in the screen's corner as a PC page prints its own («СК-29»).
 */

/** `station_tablets.TABLET_BEAT_SECONDS` on the server, kept in step by hand. */
export const TABLET_BEAT_MS = 60_000;
export const DEVICE_ID_KEY = 'prometheya.tablet.device_id';
const DEVICE_ID_RE = /^[A-Za-z0-9._:-]{8,64}$/;

export const NOT_IN_FULLY =
    'Сторінка відкрита не у Fully Kiosk — перезавантажити планшет звідси неможливо.';

/** The part of Fully Kiosk's `window.fully` this page uses. Every member may be missing. */
interface FullyBridge {
    getDeviceId?: () => string;
    getBatteryLevel?: () => number;
    isPlugged?: () => boolean;
    getFullyVersion?: () => string;
    loadStartUrl?: () => void;
    rebootDevice?: () => void;
}

interface BatteryReading {
    level: number;
    charging: boolean;
}

function fullyBridge(): FullyBridge | null {
    const candidate = (window as unknown as { fully?: unknown }).fully;
    return candidate !== null && typeof candidate === 'object' ? candidate : null;
}

/** A tablet is a page in Fully, or a page in an Android browser. */
export function runsOnTablet(): boolean {
    return fullyBridge() !== null || /Android/i.test(navigator.userAgent);
}

/** «SM-X230» from «Mozilla/5.0 (Linux; Android 14; SM-X230 Build/UP1A…) …». */
export function modelFromUserAgent(userAgent: string): string | null {
    const match = /Android [\d.]+; ([^;)]+)/.exec(userAgent);
    if (!match) return null;
    const model = (match[1] ?? '').replace(/\s+Build\/.*$/, '').trim();
    // Chrome's reduced user agent says «K» instead of the model.
    return model && model !== 'K' ? model : null;
}

function call<T>(read: (() => T) | undefined): T | null {
    if (typeof read !== 'function') return null;
    try {
        return read();
    } catch {
        return null;
    }
}

/** Thirty-two hex digits: an id no other page will mint, with no colon in it. */
export function freshId(): string {
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

/**
 * The id the tablet is known by: Fully's own when the page runs in Fully,
 * else one made here and kept in the page's storage. Storage that throws
 * (a locked-down profile) gives a fresh id each load — a new row on the
 * panel, which «Забути» clears.
 */
export function tabletDeviceId(): string {
    const fullyId = call(fullyBridge()?.getDeviceId);
    if (typeof fullyId === 'string' && DEVICE_ID_RE.test(fullyId)) return fullyId;
    try {
        const kept = localStorage.getItem(DEVICE_ID_KEY);
        if (kept && DEVICE_ID_RE.test(kept)) return kept;
        const made = freshId();
        localStorage.setItem(DEVICE_ID_KEY, made);
        return made;
    } catch {
        return freshId();
    }
}

async function browserBattery(): Promise<BatteryReading | null> {
    const getBattery = (navigator as unknown as { getBattery?: () => Promise<BatteryReading> })
        .getBattery;
    if (typeof getBattery !== 'function') return null;
    try {
        return await getBattery.call(navigator);
    } catch {
        return null;
    }
}

export async function readTablet(): Promise<TabletBeatBody> {
    const fully = fullyBridge();
    let battery: number | null = null;
    let plugged: boolean | null = null;
    const fullyLevel = call(fully?.getBatteryLevel);
    if (typeof fullyLevel === 'number') {
        battery = Math.round(fullyLevel);
        const cable = call(fully?.isPlugged);
        plugged = typeof cable === 'boolean' ? cable : null;
    } else {
        const reading = await browserBattery();
        if (reading) {
            battery = Math.round(reading.level * 100);
            plugged = reading.charging;
        }
    }
    const version = call(fully?.getFullyVersion);
    return {
        device_id: tabletDeviceId(),
        model: modelFromUserAgent(navigator.userAgent),
        app: fully
            ? `Fully${typeof version === 'string' && version ? ` ${version}` : ''}`
            : 'браузер',
        battery,
        plugged,
    };
}

/**
 * Answer first, then act: a reboot or a reload ends this page, and an answer
 * sent after it would never leave. A failed answer does not stop the act —
 * the panel then reads «відповіді не було», and the tablet's return says the rest.
 *
 * `code` is null on the bare `/station` («СК-38»); `onMove` carries out a move.
 */
export async function runTabletCommand(
    code: string | null,
    deviceId: string,
    command: TabletCommand,
    onMove: (toCode: string) => void,
): Promise<void> {
    const fully = fullyBridge();
    const answer = async (status: 'done' | 'failed', error?: string) => {
        try {
            await productionApi.ackTabletCommand(code, command.id, {
                device_id: deviceId,
                status,
                ...(error ? { error } : {}),
            });
        } catch {
            // Logged by the client; the act below does not wait on it.
        }
    };
    if (command.kind === 'move_table') {
        await answer('done');
        onMove(command.to_code);
        return;
    }
    if (command.kind === 'reload_page') {
        await answer('done');
        if (typeof fully?.loadStartUrl === 'function') fully.loadStartUrl();
        else window.location.reload();
        return;
    }
    if (typeof fully?.rebootDevice !== 'function') {
        await answer('failed', NOT_IN_FULLY);
        return;
    }
    await answer('done');
    fully.rebootDevice();
}

/**
 * The tablet's branch of `useStationBeat` («О-4b» generalised the beat).
 * `enabled` is how the station hook switches it off on a PC; left out, it
 * behaves exactly as it did before the PC had a beat of its own. `onMove`
 * carries out a move from «Пристрої» («СК-38»). Returns the kiosk identity.
 */
export function useTabletBeat(
    code: string,
    commandWaiting: boolean,
    enabled = true,
    onMove: (toCode: string) => void = () => undefined,
): string | null {
    const beatNow = useRef<(() => Promise<void>) | null>(null);
    const [kioskId, setKioskId] = useState<string | null>(null);
    // Read through a ref: a new function on every render must not restart the beat.
    const moveRef = useRef(onMove);
    useEffect(() => {
        moveRef.current = onMove;
    }, [onMove]);

    useEffect(() => {
        if (!enabled || !runsOnTablet()) return;
        const stopMeter = startWedgeMeter();
        const stopTouches = startTouchCounter();
        let stopped = false;
        let inFlight = false;
        // A beat asked for while one is on the wire runs right after it: the
        // one on the wire left before the command was sent and does not bring it.
        let again = false;
        // A command is acted on once even if a slow answer and the next beat
        // were ever to cross.
        const handled = new Set<string>();

        const run = async (): Promise<boolean> => {
            inFlight = true;
            const bursts = takeBursts();
            // «Т-6a»: taken as the beat leaves and never handed back.
            const touches = takeTouches();
            let delivered = false;
            try {
                const body = { ...(await readTablet()), bursts, touches };
                const answer = await productionApi.tabletBeat(code, body);
                delivered = true;
                noteBeatAnswered();
                if (!stopped && answer.kiosk_id !== undefined) setKioskId(answer.kiosk_id);
                for (const command of answer.commands) {
                    if (handled.has(command.id)) continue;
                    handled.add(command.id);
                    await runTabletCommand(code, body.device_id, command, (toCode) =>
                        moveRef.current(toCode),
                    );
                }
            } catch {
                // The next beat tries again; a tablet that stays silent is
                // what «Пристрої» and the watch are for.
            } finally {
                if (!delivered) putBackBursts(bursts);
                inFlight = false;
                if (again && !stopped) {
                    again = false;
                    void beat();
                }
            }
            return delivered;
        };

        // The beat on the wire, for the outbox: it waits for this one.
        let current: Promise<boolean> = Promise.resolve(false);

        const beat = (): Promise<boolean> => {
            if (stopped) return Promise.resolve(false);
            if (inFlight) {
                again = true;
                return current;
            }
            current = run();
            return current;
        };

        beatNow.current = async () => {
            await beat();
        };
        // «СК-20c»: the tablet declares nothing, but its scans name it all the same.
        setOutboxBeat(beat, tabletDeviceId());
        void beat();
        const timer = setInterval(() => void beat(), TABLET_BEAT_MS);
        return () => {
            stopped = true;
            clearInterval(timer);
            beatNow.current = null;
            setOutboxBeat(null);
            stopMeter();
            stopTouches();
        };
    }, [code, enabled]);

    useEffect(() => {
        if (commandWaiting) void beatNow.current?.();
    }, [commandWaiting]);

    return kioskId;
}
