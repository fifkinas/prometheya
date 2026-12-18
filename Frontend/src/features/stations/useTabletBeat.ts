import { useEffect, useRef, useState } from 'react';

import { productionApi, type TabletCommand } from '@/api/production.api';

import { beatFacts, noteBeatAnswered, setOutboxBeat } from './scanOutbox';
import {
    tabletCarrier,
    tabletDeviceId,
    runsOnTablet,
    type TabletCarrier,
    type TabletReading,
} from './tabletShell';
import { startTouchCounter, takeTouches } from './touchCounter';
import { putBackBursts, startWedgeMeter, takeBursts } from './wedgeMeter';

export {
    DEVICE_ID_KEY,
    freshId,
    modelFromUserAgent,
    runsOnTablet,
    tabletDeviceId,
} from './tabletShell';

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
 * What it reads comes through the tablet's carrier (`tabletShell.ts`,
 * «Т-13b»): our shell's bridge, Fully Kiosk's JavaScript interface, or the
 * browser's own battery read. A field it cannot read is sent empty — the panel
 * says «невідомо», never a guess. Every answer's screens plan and `shell_mark`
 * go back to the carrier, and a new `tablet_screen_mark` in the station view
 * makes the page beat at once, as a waiting command does.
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

/**
 * What the tablet is and what it runs, read through its carrier
 * (`tabletShell.ts`, «Т-13b»): our shell, Fully, or a bare browser.
 */
export async function readTablet(carrier: TabletCarrier = tabletCarrier()): Promise<TabletReading> {
    return carrier.read();
}

/**
 * Answer first, then act: a reboot or a reload ends this page, and an answer
 * sent after it would never leave. A failed answer does not stop the act —
 * the panel then reads «відповіді не було», and the tablet's return says the rest.
 * A reboot the carrier refuses (a bare browser, our shell's «too_soon») is
 * answered `failed` with its reason.
 *
 * `code` is null on the bare `/station` («СК-38»); `onMove` carries out a move.
 */
export async function runTabletCommand(
    code: string | null,
    deviceId: string,
    command: TabletCommand,
    onMove: (toCode: string) => void,
    carrier: TabletCarrier = tabletCarrier(),
): Promise<void> {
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
        carrier.reload();
        return;
    }
    const outcome = await carrier.reboot();
    if (!outcome.ok) {
        await answer('failed', outcome.error);
        return;
    }
    await answer('done');
    outcome.act?.();
}

/**
 * The tablet's branch of `useStationBeat` («О-4b» generalised the beat).
 * `enabled` is how the station hook switches it off on a PC; left out, it
 * behaves exactly as it did before the PC had a beat of its own. `onMove`
 * carries out a move from «Пристрої» («СК-38»); `screenMark` is the station
 * view's `tablet_screen_mark` («Т-13a»). Returns the kiosk identity.
 */
export function useTabletBeat(
    code: string,
    commandWaiting: boolean,
    enabled = true,
    onMove: (toCode: string) => void = () => undefined,
    screenMark: string | null = null,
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
                const carrier = tabletCarrier();
                // «СК-56»: the held scans and the storage's answer, for «Пристрої».
                const body = { ...(await readTablet(carrier)), bursts, touches, ...beatFacts() };
                const answer = await productionApi.tabletBeat(code, body);
                delivered = true;
                noteBeatAnswered();
                if (!stopped && answer.kiosk_id !== undefined) setKioskId(answer.kiosk_id);
                carrier.follow(answer.screen, answer.shell_mark);
                for (const command of answer.commands) {
                    if (handled.has(command.id)) continue;
                    handled.add(command.id);
                    await runTabletCommand(
                        code,
                        body.device_id,
                        command,
                        (toCode) => moveRef.current(toCode),
                        carrier,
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

    // «Т-13a»: a new screens plan reaches the tablet in seconds, not at the next minute.
    const seenMark = useRef(screenMark);
    useEffect(() => {
        if (screenMark === seenMark.current) return;
        seenMark.current = screenMark;
        if (screenMark) void beatNow.current?.();
    }, [screenMark]);

    return kioskId;
}
