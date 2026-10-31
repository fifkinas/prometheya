import type { ScanResult } from '@/api/production.api';

import { CHAIN_WAIT_GIVE_UP_MS, type OutboxRow } from './scanOutbox';

/**
 * The words of the scan outbox («СК-20», plan P-32 D5), in one place for the
 * tile's strip, the list under it and the tests: amber while a scan is kept
 * on the device, green with two times once the server took it.
 */

const KYIV_HM = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    hour: '2-digit',
    minute: '2-digit',
});

export function hmOf(value: string | number): string {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? '' : KYIV_HM.format(date);
}

export const QUEUED_TEXT =
    "Збережено на цьому пристрої — сервер не відповідає. Піде само, коли зв'язок повернеться";

/** The chain rule's wait, with the server's own count of tries. */
export function chainWaitText(attempts: number): string {
    return `Чекає на попередній етап — спробує ще раз через 60 с (спроба ${attempts})`;
}

export const CHAIN_STUCK_TEXT =
    'Не прийнято: попередній етап не надійшов за добу — покличте бригадира';

/**
 * The two times of a scan the outbox delivered: when it is recorded and when
 * it reached the server, or the server's own time when it did not believe the
 * device's. The arrival is this page's clock less its drift, so both times are
 * the server's.
 */
export function deliveredText(result: ScanResult, sentAt: number): string {
    const recorded = hmOf(result.event.scanned_at);
    if (result.time_corrected) return `Записано о ${recorded} (час сервера)`;
    const arrival = sentAt - (result.drift_seconds ?? 0) * 1000;
    return `Записано о ${recorded} (надіслано ${hmOf(arrival)})`;
}

/** A chain wait older than the server's day is the foreman's to look at. */
export function isStuck(row: OutboxRow, now = Date.now()): boolean {
    const at = Date.parse(row.scanned_at);
    return (
        row.chain_attempts !== undefined && !Number.isNaN(at) && now - at > CHAIN_WAIT_GIVE_UP_MS
    );
}

/** One held scan's state, in the word the foreman reads off the screen. */
export function heldWord(row: OutboxRow): string {
    if (row.chain_attempts === undefined) return 'очікує';
    if (isStuck(row)) return 'не прийнято — покличте бригадира';
    return `чекає на попередній етап (спроба ${row.chain_attempts ?? row.attempts})`;
}
