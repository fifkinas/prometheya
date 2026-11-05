import { log } from '@/lib/log';

/**
 * Which table this PC stands at, decided by scanning the table's own sticker
 * («О-4», 19.09.2026).
 *
 * The station unit used to carry the table code: `station-kiosk@weld_1`, with
 * the code in the URL, in the systemd instance and in the Chromium profile
 * path. That made a PC a fixture of one bench — moving it meant an SSH
 * session, three commands and the kiosk password typed again — and the plant
 * moves PCs. So the unit is instance-less and opens a bare `/station`, and the
 * PC learns its table the way everyone else on the floor learns it: from the
 * laminated sticker, read by the scanner that is already on the bench.
 *
 * The code is kept in localStorage, not in a cookie or a file: the kiosk
 * profile (`--user-data-dir`) is what survives a reboot, and it is the same
 * store the kiosk cookie already lives in. A profile wiped or re-imaged loses
 * the code, and then the screen asks for the sticker — which is why the
 * sticker belongs on the TABLE and never on the monitor.
 */

/** Where the code is kept. One key, spelled once. */
export const STATION_CODE_KEY = 'station.code';

/**
 * The table a move from «Пристрої» took this tablet off («СК-38»).
 *
 * A tablet still on an old start URL `/station/<code>` keeps working as it did,
 * but its next boot opens that URL again, and the cookie is now bound elsewhere.
 * Only the code kept here sends the page to the bare `/station` instead, so a
 * tablet nobody moved never reads this.
 */
export const STATION_MOVED_OFF_KEY = 'station.moved_off';

/**
 * How long a second scan has to confirm a move.
 *
 * Moving a PC that is already working is the one destructive thing a scan can
 * do here, so it takes two of them: a sticker brushed by a scanner aimed at a
 * pack must not walk the screen off the bench. Ten seconds is long enough to
 * reach for the sticker again and short enough that the prompt is gone before
 * anyone wonders what it was. The hook's own repeat filter drops an identical
 * code inside 1.5 s, so the confirming scan is always a deliberate second one.
 */
export const REHOME_WINDOW_MS = 10_000;

/** What `workplaces.code` admits: the server's own rule, `^[0-9a-z_]{1,16}$`. */
const CODE = /^[0-9a-z_]{1,16}$/;

/**
 * A table sticker, as the scanner types it.
 *
 * The sticker carries the address a phone opens — `https://svarog.net.ua/w/weld_1`
 * — because one printed symbol serves both readers. Any host is accepted: the
 * plant answers to a name and to an address, and a sticker printed before
 * split DNS names the other one.
 */
const STICKER = /^https?:\/\/[^/]+\/w\/([0-9a-zA-Z_]{1,16})\/?$/;

/** The table code a scan names, or null when the burst was not a sticker. */
export function tableCodeFromScan(text: string): string | null {
    const code = STICKER.exec(text.trim())?.[1];
    // Lower-cased the way the server reads a code, so a sticker printed in
    // capitals homes the PC to the same table the socket topic accepts.
    return code ? code.toLowerCase() : null;
}

/** The table this PC was left on, or null when it has never been told. */
export function readHomedCode(): string | null {
    try {
        const stored = window.localStorage.getItem(STATION_CODE_KEY);
        // Validated rather than trusted: a hand-edited or half-written profile
        // would otherwise send the station to a URL no route matches.
        return stored !== null && CODE.test(stored) ? stored : null;
    } catch (error) {
        log.error(`Failed to read localStorage key ${STATION_CODE_KEY}`, error);
        return null;
    }
}

/** Remember the table, so the next boot opens it without a scan. */
export function writeHomedCode(code: string): void {
    try {
        window.localStorage.setItem(STATION_CODE_KEY, code);
        if (window.localStorage.getItem(STATION_MOVED_OFF_KEY) === code) {
            window.localStorage.removeItem(STATION_MOVED_OFF_KEY);
        }
    } catch (error) {
        // A PC whose storage refuses to write still works for this shift — it
        // will ask for the sticker again after a reboot, and the screen says
        // nothing, because there is nothing the person at the bench can do.
        log.error(`Failed to write localStorage key ${STATION_CODE_KEY}`, error);
    }
}

/** What a move from «Пристрої» leaves behind: the new home, and the table it left. */
export function recordTabletMove(from: string | null, to: string): void {
    writeHomedCode(to);
    if (from === null || from === to) return;
    try {
        window.localStorage.setItem(STATION_MOVED_OFF_KEY, from);
    } catch (error) {
        log.error(`Failed to write localStorage key ${STATION_MOVED_OFF_KEY}`, error);
    }
}

/** The table a move took this tablet off, or null. */
export function readMovedOff(): string | null {
    try {
        return window.localStorage.getItem(STATION_MOVED_OFF_KEY);
    } catch (error) {
        log.error(`Failed to read localStorage key ${STATION_MOVED_OFF_KEY}`, error);
        return null;
    }
}

/**
 * Forget the table, but only when it is `code` — the one the server has just
 * said does not exist («СК-13»). A PC remembered at another table keeps it: a
 * hand-typed URL naming a dead code must not unseat the PC's real bench.
 */
export function forgetHomedCode(code: string): void {
    try {
        if (window.localStorage.getItem(STATION_CODE_KEY) === code) {
            window.localStorage.removeItem(STATION_CODE_KEY);
        }
    } catch (error) {
        log.error(`Failed to clear localStorage key ${STATION_CODE_KEY}`, error);
    }
}
