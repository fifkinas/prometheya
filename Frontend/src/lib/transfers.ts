/**
 * File transfers in flight («Ю-7c»).
 *
 * A big upload (a 3D model, a photo, a recording) goes through `xhrUpload` or
 * `api.upload`, and at most call sites it is not a React Query mutation, so
 * the self-update could not see it: on 14.12.2026 a deploy reloaded a hidden
 * tab in the middle of a model upload, the transfer was cut, nothing was
 * stored, and nothing said so. The two transports count themselves here, and
 * `appUpdate.ts` holds the reload while the count is above zero.
 *
 * A form sends its files one after another (an order's attachments), so the
 * count touches zero between two of them. The end of the last transfer counts
 * only once nothing new has begun for `TRANSFERS_SETTLE_MS`.
 *
 * Imports nothing from `api/` or `appUpdate`, so either may import it.
 */

/** How long after the last transfer a next one may still begin. */
export const TRANSFERS_SETTLE_MS = 2_000;

let inFlight = 0;
let settling: ReturnType<typeof setTimeout> | null = null;
const idleListeners = new Set<() => void>();

/**
 * Counts one transfer in; returns its release. The release is safe to call
 * twice: only the first call counts the transfer out.
 */
export function beginTransfer(): () => void {
    inFlight += 1;
    if (settling !== null) {
        clearTimeout(settling);
        settling = null;
    }
    let released = false;
    return () => {
        if (released) return;
        released = true;
        inFlight -= 1;
        if (inFlight > 0) return;
        settling = setTimeout(() => {
            settling = null;
            for (const fn of [...idleListeners]) fn();
        }, TRANSFERS_SETTLE_MS);
    };
}

/** How many file transfers are open right now. */
export function transfersInFlight(): number {
    return inFlight;
}

/** Whether a reload must wait: a transfer is open, or the last one ended a moment ago. */
export function transfersHold(): boolean {
    return inFlight > 0 || settling !== null;
}

/** Calls `fn` once the transfers have ended and settled; returns the unsubscribe. */
export function onTransfersIdle(fn: () => void): () => void {
    idleListeners.add(fn);
    return () => {
        idleListeners.delete(fn);
    };
}
