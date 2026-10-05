import { classifyScan } from './scans';
import { isEditableTarget } from './useWedgeScanner';

/**
 * The pilot's instrument at the scanner («СК-3», 05.10.2026): what every burst
 * the scanner typed looked like, sent to the server with the tablet's beat.
 *
 * The scan hook (`useWedgeScanner`) cannot be this instrument. It starts its
 * buffer over after a 400 ms pause, takes a burst slower than 120 ms only with
 * a warning («СК-6») and drops what does not end as a label, so what a
 * scanner behind an Android OTG hub really types is not what the hook
 * delivers — and that gap is exactly the pilot's second number («ten of ten
 * serials whole, under 120 ms»), and the slowest pause read here is what says
 * whether 400 ms is the right ceiling. Three hook instances also run at once
 * on a station page (homing, the badge seat, the work screen), so their own
 * counts would triple.
 *
 * So one listener per page, started by the tablet's beat and only on a tablet:
 * a burst here runs from its first key to Enter, and only a second of silence
 * starts it over. For each it keeps the length, the longest pause between two
 * of its keys (the pause before Enter included — the hook counts that one
 * too), the moment, and the shape `classifyScan` gives it. The text itself
 * never leaves the page.
 *
 * A key aimed at a field the person is typing in is left alone, as the hook
 * leaves it: the unlock password and the PIN are typed on the tablet's own
 * keyboard and are not the scanner's.
 */

/** A second of silence ends a burst that never reached Enter. */
export const WEDGE_IDLE_MS = 1000;
/** `pilot_meter.BURSTS_PER_BEAT` on the server, kept in step by hand. */
export const BURSTS_QUEUED = 60;

export type BurstShape = 'serial' | 'badge' | 'table' | 'other';

export interface MeteredBurst {
    len: number;
    max_gap_ms: number;
    /** Epoch milliseconds of the Enter. */
    at: number;
    shape: BurstShape;
}

interface Pending {
    text: string;
    lastAt: number;
    maxGap: number;
}

let users = 0;
let queue: MeteredBurst[] = [];
let pending: Pending | null = null;

function keep(burst: MeteredBurst): void {
    queue.push(burst);
    // The newest are what the pilot reads («the last ten»); a jammed trigger
    // between two beats loses its oldest bursts, not its latest.
    if (queue.length > BURSTS_QUEUED) queue = queue.slice(-BURSTS_QUEUED);
}

function onKeyDown(event: KeyboardEvent): void {
    if (isEditableTarget(event.target)) return;
    const now = Date.now();
    if (pending !== null && now - pending.lastAt > WEDGE_IDLE_MS) pending = null;

    if (event.key === 'Enter') {
        if (pending !== null) {
            keep({
                len: pending.text.length,
                max_gap_ms: Math.round(Math.max(pending.maxGap, now - pending.lastAt)),
                at: now,
                shape: classifyScan(pending.text).kind,
            });
        }
        pending = null;
        return;
    }

    if (event.key.length !== 1 || event.ctrlKey || event.metaKey || event.altKey) return;
    if (pending === null) {
        pending = { text: event.key, lastAt: now, maxGap: 0 };
        return;
    }
    pending.maxGap = Math.max(pending.maxGap, now - pending.lastAt);
    pending.text += event.key;
    pending.lastAt = now;
}

/** Start listening; the returned function stops this user's share of it. */
export function startWedgeMeter(): () => void {
    users += 1;
    if (users === 1) document.addEventListener('keydown', onKeyDown, true);
    let stopped = false;
    return () => {
        if (stopped) return;
        stopped = true;
        users -= 1;
        if (users === 0) {
            document.removeEventListener('keydown', onKeyDown, true);
            pending = null;
            queue = [];
        }
    };
}

/** Everything heard since the last take, oldest first; the queue is emptied. */
export function takeBursts(): MeteredBurst[] {
    const taken = queue;
    queue = [];
    return taken;
}

/** A beat that did not reach the server hands its bursts back for the next one. */
export function putBackBursts(bursts: MeteredBurst[]): void {
    if (bursts.length === 0) return;
    queue = [...bursts, ...queue].slice(-BURSTS_QUEUED);
}
