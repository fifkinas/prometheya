import type { PersonnelBoard, PersonnelItem } from '@/api/personnel.api';

/**
 * The personnel board saves itself («И-6») — the first canvas here that does.
 *
 * The hall is a plan edited rarely and on purpose, so it has «Зберегти схему».
 * The board is moved around during a morning briefing, often on a phone, and
 * a save button on a phone canvas is the one thing a hand forgets. So every
 * change is sent on its own: a moment after the last one, never more often
 * than the gap below, one request at a time, and a change made while a save
 * is on the wire goes in the next one.
 *
 * Plain TypeScript and not a hook: the timing is the whole of the rule, and a
 * test drives it with fake timers without rendering anything.
 */

/** Quiet time after the last change before it is sent. */
export const AUTOSAVE_DEBOUNCE_MS = 1500;
/** The least time between two saves: a person dragging cards without a pause. */
export const AUTOSAVE_MIN_GAP_MS = 3000;

export type SaveStatus =
    /** The server holds everything on screen. */
    | { kind: 'clean' }
    /** A change is waiting for the quiet moment or is on the wire. */
    | { kind: 'saving' }
    /** The last save was refused; the next change, or «Спробувати ще раз», sends it again. */
    | { kind: 'failed'; error: unknown }
    /** Somebody saved a newer board; nothing is sent until it is loaded. */
    | { kind: 'stale'; error: unknown };

export interface Autosave {
    /** Take the server's board as it is: nothing waiting, saving running again. */
    load(board: PersonnelBoard): void;
    /**
     * A change on screen: the whole list as it now stands, and the version it
     * was drawn over. That version counts only while nothing is waiting, and
     * only when it is newer than the one the last save answered with.
     */
    change(items: PersonnelItem[], base: number): void;
    /** Send now whatever is waiting: the tab hidden, the inspector closed, the page left. */
    flush(): void;
}

interface Options {
    save: (version: number, items: PersonnelItem[]) => Promise<PersonnelBoard>;
    /** The server's answer: its version is what the next save is drawn over. */
    onSaved: (board: PersonnelBoard) => void;
    onStatus: (status: SaveStatus) => void;
    /** A 409 over a newer version, as opposed to any other refusal. */
    isStale: (error: unknown) => boolean;
    now?: () => number;
}

export function createAutosave({
    save,
    onSaved,
    onStatus,
    isStale,
    now = Date.now,
}: Options): Autosave {
    let items: PersonnelItem[] = [];
    let base = 0;
    /** Changes made since the board was loaded, and how many of them the server holds. */
    let made = 0;
    let held = 0;
    let onTheWire = false;
    let stopped = false;
    let lastSent = Number.NEGATIVE_INFINITY;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const waiting = () => made !== held;

    const clearTimer = () => {
        if (timer !== null) {
            clearTimeout(timer);
            timer = null;
        }
    };

    const schedule = () => {
        if (stopped) return;
        clearTimer();
        const wait = Math.max(AUTOSAVE_DEBOUNCE_MS, lastSent + AUTOSAVE_MIN_GAP_MS - now());
        timer = setTimeout(() => {
            timer = null;
            void send();
        }, wait);
    };

    const send = async () => {
        if (stopped || onTheWire || !waiting()) return;
        onTheWire = true;
        const sent = made;
        lastSent = now();
        onStatus({ kind: 'saving' });
        try {
            const saved = await save(base, items);
            base = saved.version;
            held = sent;
            onSaved(saved);
            onStatus(waiting() ? { kind: 'saving' } : { kind: 'clean' });
        } catch (error) {
            if (isStale(error)) {
                stopped = true;
                clearTimer();
                onStatus({ kind: 'stale', error });
            } else {
                onStatus({ kind: 'failed', error });
            }
        }
        onTheWire = false;
        // A change made while this one was on the wire goes in the next save;
        // a refusal with nothing new behind it waits for the person.
        if (made !== sent) schedule();
    };

    return {
        load(board) {
            clearTimer();
            items = board.items;
            base = board.version;
            made = 0;
            held = 0;
            stopped = false;
            onStatus({ kind: 'clean' });
        },
        change(next, drawnOver) {
            // A newer board the page adopted while nothing waited moves the
            // version on; a page that has not re-rendered since the last
            // answer never moves it back.
            if (!waiting() && !onTheWire) base = Math.max(base, drawnOver);
            items = next;
            made += 1;
            if (stopped) return;
            onStatus({ kind: 'saving' });
            schedule();
        },
        flush() {
            clearTimer();
            void send();
        },
    };
}
