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
 * Imports nothing from `api/` or `appUpdate`, so either may import it.
 */

let inFlight = 0;
const idleListeners = new Set<() => void>();

/**
 * Counts one transfer in; returns its release. The release is safe to call
 * twice: only the first call counts the transfer out.
 */
export function beginTransfer(): () => void {
    inFlight += 1;
    let released = false;
    return () => {
        if (released) return;
        released = true;
        inFlight -= 1;
        if (inFlight === 0) {
            for (const fn of [...idleListeners]) fn();
        }
    };
}

/** How many file transfers are open right now. */
export function transfersInFlight(): number {
    return inFlight;
}

/** Calls `fn` each time the last open transfer ends; returns the unsubscribe. */
export function onTransfersIdle(fn: () => void): () => void {
    idleListeners.add(fn);
    return () => {
        idleListeners.delete(fn);
    };
}
