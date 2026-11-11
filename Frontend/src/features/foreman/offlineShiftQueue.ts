import { get, update } from 'idb-keyval';

import type { SyncShiftPayload } from '@/types';

/**
 * The foreman's offline shift reports («СК-43», plan P-102, 11.11.2026).
 *
 * A close with no network puts the report — the crew's attendance, what the
 * timesheet and the pay are computed from — into IndexedDB under one key,
 * `pending_shifts`, in whatever browser the book is open in. This module is
 * the only code that touches that key.
 *
 * **Every write goes through `update()`.** The replay that lived on the kiosk
 * page read the list, awaited each send and then stored the list it had read
 * at the start — a report queued during those awaits was erased. With the
 * replay and the close on one page that race is reachable, so nothing here
 * ever writes back a list it read before an `await`: `update()` reads and
 * writes inside one IndexedDB transaction.
 *
 * **The stored shape does not change**: an array of `SyncShiftPayload`, as
 * the plant's tablets already hold it, so a report queued before this module
 * existed still replays. A stored value that is not an array reads as empty
 * and a read never rewrites it.
 */

export const QUEUE_KEY = 'pending_shifts';

type Listener = () => void;
const listeners = new Set<Listener>();

/** Tell every open notice that the queue changed under it. */
function changed() {
    for (const listener of listeners) listener();
}

/**
 * Called after every write this module makes, so the book's notice shows a
 * report queued by the close at once instead of at the next 30 s tick.
 * Returns the unsubscribe.
 */
export function onQueueChange(listener: Listener): () => void {
    listeners.add(listener);
    return () => {
        listeners.delete(listener);
    };
}

/** What waits on this device, oldest first. */
export async function readQueue(): Promise<SyncShiftPayload[]> {
    const stored: unknown = await get(QUEUE_KEY);
    return Array.isArray(stored) ? (stored as SyncShiftPayload[]) : [];
}

/**
 * Appends a report. A stored value that is not an array holds nothing this
 * code could ever send, so the new report starts a list rather than being
 * dropped beside it.
 */
export async function enqueue(payload: SyncShiftPayload): Promise<void> {
    await update(QUEUE_KEY, (old: unknown) =>
        Array.isArray(old) ? [...(old as SyncShiftPayload[]), payload] : [payload],
    );
    changed();
}

/**
 * Removes ONE entry equal to `payload` — the first whose JSON is the same.
 * Two identical reports are two entries; delivering one must not take the
 * other with it. A value that is not an array is left as it is.
 */
export async function removeSent(payload: SyncShiftPayload): Promise<void> {
    const sent = JSON.stringify(payload);
    await update(QUEUE_KEY, (old: unknown) => {
        if (!Array.isArray(old)) return old;
        const list = old as unknown[];
        const at = list.findIndex((entry) => JSON.stringify(entry) === sent);
        return at < 0 ? list : [...list.slice(0, at), ...list.slice(at + 1)];
    });
    changed();
}
