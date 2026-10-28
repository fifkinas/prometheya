import { useCallback, useEffect, useRef, useState } from 'react';
import type { KeyboardEvent as ReactKeyboardEvent } from 'react';

/**
 * A USB «wedge» barcode scanner: a device that types what it reads, as a burst
 * of keystrokes ending in Enter (batch «З», 11.09.2026).
 *
 * Read from a DOCUMENT-level keydown buffer, not from a hidden input kept in
 * focus. The focus loop was the obvious design and the wrong one: it fights
 * the defect picker and every Modal for the focus they need, and a scan that
 * arrives while a Chromium dialog holds the focus goes nowhere at all, with
 * nothing on screen to say so.
 *
 * What makes a burst a scan, and not a person at a keyboard:
 * - more than 400 ms between two keys starts the buffer over (a scanner types
 *   a whole label in a few milliseconds; a person cannot keep up even that);
 * - a burst with a pause over 120 ms is still a scan, delivered with `slow`
 *   set («СК-6», 05.10.2026): before, it was dropped without a word, and a
 *   scanner that types slowly through a long cable or a tablet's USB hub
 *   produced nothing at all. The station says «сканер повільний» instead;
 * - Enter ends it, and fewer than six characters is not a label. Two to five
 *   is a scanner that lost characters, and a station that asked for notices
 *   says so; nought or one is a stray key and an Enter, and says nothing.
 *   A burst that never gets its Enter is dropped, unless the caller passes
 *   `onIncomplete` («О-4d»: the bare `/station`) or asks for notices («СК-12»:
 *   every work screen); either way the screen says the scanner sends no CR
 *   suffix;
 * - a key aimed at an editable element is the person typing there, and is
 *   left alone — the manual serial field and the unlock password among them;
 * - the same serial again inside 1.5 s is the trigger held a moment too long,
 *   and is dropped rather than recorded twice.
 *
 * The Enter that ends a scan has its default prevented. After a tap on
 * «Готово» that button keeps the focus, and the scanner's Enter would press it
 * again for the next unit. The Enter of a short burst is kept from it too: a
 * scanner that lost half a label must not press «Готово» with what is left.
 *
 * A field that wants the scanner back while it holds the focus — the manual
 * serial field, which a worker taps into and walks away from, and the run's
 * quantity on assembly — passes its keys to `fieldKeyDown` (review of
 * 11.09.2026). There the strict 120 ms rule holds: a person typing a number
 * slowly into a field is a person typing, never a slow scanner. A burst that
 * lands in a field is put back as it was and goes to EVERY hook on the page,
 * not only to the one that owns the field: a badge scanned into the quantity
 * field is the badge seat's business, and before «СК-6» it was lost.
 */

export const WEDGE_GAP_MS = 120;
/** The longest pause a burst on the document may hold and still be a scan («СК-6»). */
export const WEDGE_SLOW_GAP_MS = 400;
export const WEDGE_MIN_LENGTH = 6;
/** The shortest burst that is a scanner losing characters rather than a stray key. */
export const WEDGE_SHORT_MIN_LENGTH = 2;
export const WEDGE_REPEAT_MS = 1500;

export interface ScanInfo {
    /** A pause over `WEDGE_GAP_MS` inside the burst: the scanner, its cable or its hub is slow. */
    slow: boolean;
}

/** What a station says about the scanner itself, above what the server said about the pack. */
export type ScannerNotice =
    | { kind: 'slow' }
    | { kind: 'short'; length: number }
    /** «СК-12»: a burst of a label's length that never got its Enter, as it was typed. */
    | { kind: 'no-enter'; text: string };

interface WedgeScannerOptions {
    enabled: boolean;
    onScan: (code: string, info: ScanInfo) => void;
    /**
     * Keep `notice` for the screen. Only the station's own kind asks: the
     * homing and badge hooks read the same bursts, and three notices of one
     * burst would be two too many.
     */
    notices?: boolean;
    /**
     * A burst of at least `WEDGE_MIN_LENGTH` keys that never got its Enter:
     * nothing came for `WEDGE_SLOW_GAP_MS` after the last key («О-4d»). The
     * bare `/station` asks, because it has no notice of its own; a caller
     * with `notices` gets the same burst as a `no-enter` notice instead
     * («СК-12»), and a caller with neither drops it without a word.
     */
    onIncomplete?: (text: string) => void;
}

export interface WedgeScanner {
    /**
     * For an editable field's onKeyDown. When the key is the Enter that ends a
     * scanner burst, the Enter is kept from submitting the form, `restore` gets
     * the value the field held before the burst began, the field gives the
     * focus back, and the code goes to every hook on the page like any other
     * scan.
     */
    fieldKeyDown: (
        event: ReactKeyboardEvent<HTMLInputElement>,
        restore: (before: string) => void,
    ) => void;
    /** The last burst's word about the scanner, when `notices` was asked for; else null. */
    notice: ScannerNotice | null;
}

interface Burst {
    text: string;
    lastKeyAt: number;
    /** The longest pause between two keys of this burst, the one before Enter included. */
    maxGap: number;
}

type KeyLike = Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'altKey'>;

type Fed = { kind: 'code'; code: string; slow: boolean } | { kind: 'short'; length: number };

/** Is this key meant for a field the person is typing in? */
export function isEditableTarget(target: EventTarget | null): boolean {
    if (!(target instanceof HTMLElement)) return false;
    const tag = target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
    // `isContentEditable` is the browser's answer; jsdom does not compute it,
    // so the attribute is asked as well — inherited from any ancestor.
    if (target.isContentEditable) return true;
    return target.closest('[contenteditable]:not([contenteditable="false"])') !== null;
}

/**
 * One key into a burst: what the burst was when this key is the Enter that
 * ends it. `ceiling` is the pause that starts the buffer over.
 */
function feed(burst: Burst, event: KeyLike, now: number, ceiling: number): Fed | null {
    const gap = now - burst.lastKeyAt;
    burst.lastKeyAt = now;
    if (gap > ceiling) {
        burst.text = '';
        burst.maxGap = 0;
    } else if (burst.text !== '') {
        burst.maxGap = Math.max(burst.maxGap, gap);
    }

    if (event.key === 'Enter') {
        const code = burst.text;
        const slow = burst.maxGap > WEDGE_GAP_MS;
        burst.text = '';
        burst.maxGap = 0;
        if (code.length >= WEDGE_MIN_LENGTH) return { kind: 'code', code, slow };
        if (code.length >= WEDGE_SHORT_MIN_LENGTH) return { kind: 'short', length: code.length };
        return null;
    }

    // One printable character. Shift is a key of its own and says nothing; a
    // chord with Ctrl or Alt is a shortcut, not a label.
    if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
        burst.text += event.key;
    }
    return null;
}

type FieldScanListener = (code: string, at: number) => void;

/**
 * Every enabled hook on the page, as a field hands a burst out. A module-level
 * set rather than a DOM event: the burst never leaves this file, and the set
 * is typed end to end.
 */
const fieldScanListeners = new Set<FieldScanListener>();

export function useWedgeScanner({
    enabled,
    onScan,
    notices = false,
    onIncomplete,
}: WedgeScannerOptions): WedgeScanner {
    // Kept out of the listener's effect: a caller passing a fresh arrow on
    // every render must not detach and re-attach the listener, which would
    // empty the buffer in the middle of a burst.
    const onScanRef = useRef(onScan);
    useEffect(() => {
        onScanRef.current = onScan;
    }, [onScan]);

    const [notice, setNotice] = useState<ScannerNotice | null>(null);
    const noticesRef = useRef(notices);
    useEffect(() => {
        noticesRef.current = notices;
    }, [notices]);
    const onIncompleteRef = useRef(onIncomplete);
    useEffect(() => {
        onIncompleteRef.current = onIncomplete;
    }, [onIncomplete]);

    // One repeat filter for the document and the field alike: a trigger held
    // too long is one scan whichever of the two read it.
    const lastRef = useRef({ code: '', at: Number.NEGATIVE_INFINITY });
    const fieldBurst = useRef({ text: '', lastKeyAt: 0, maxGap: 0, before: '' });

    const deliver = useCallback((code: string, now: number, info: ScanInfo) => {
        const last = lastRef.current;
        if (code === last.code && now - last.at < WEDGE_REPEAT_MS) return;
        lastRef.current = { code, at: now };
        if (noticesRef.current) setNotice(info.slow ? { kind: 'slow' } : null);
        onScanRef.current(code, info);
    }, []);

    useEffect(() => {
        if (!enabled) return;

        const burst: Burst = { text: '', lastKeyAt: 0, maxGap: 0 };
        // «О-4d»: the burst that ends with no Enter, told when the pause that
        // would start the buffer over has passed. Armed only for a caller
        // that asked — by `onIncomplete` or, since «СК-12», by `notices` (the
        // owner 28.10.2026: a scanner that beeped at a work table and a screen
        // that changed nothing) — and only after a key that added to the burst.
        let silence: ReturnType<typeof setTimeout> | undefined;
        const endsWithoutEnter = () => {
            silence = undefined;
            const text = burst.text;
            if (text.length < WEDGE_MIN_LENGTH) return;
            burst.text = '';
            burst.maxGap = 0;
            onIncompleteRef.current?.(text);
            if (noticesRef.current) setNotice({ kind: 'no-enter', text });
        };

        const onKeyDown = (event: KeyboardEvent) => {
            if (isEditableTarget(event.target)) return;
            const now = Date.now();
            const fed = feed(burst, event, now, WEDGE_SLOW_GAP_MS);
            clearTimeout(silence);
            silence = undefined;
            if (fed === null) {
                if ((onIncompleteRef.current || noticesRef.current) && burst.text !== '') {
                    silence = setTimeout(endsWithoutEnter, WEDGE_SLOW_GAP_MS + 1);
                }
                return;
            }
            event.preventDefault();
            if (fed.kind === 'short') {
                if (noticesRef.current) setNotice({ kind: 'short', length: fed.length });
                return;
            }
            deliver(fed.code, now, { slow: fed.slow });
        };

        const onFieldScan: FieldScanListener = (code, at) => deliver(code, at, { slow: false });

        // Capture phase: the scan is recognised before anything under the
        // focus has had a chance to act on the Enter.
        document.addEventListener('keydown', onKeyDown, true);
        fieldScanListeners.add(onFieldScan);
        return () => {
            clearTimeout(silence);
            document.removeEventListener('keydown', onKeyDown, true);
            fieldScanListeners.delete(onFieldScan);
        };
    }, [enabled, deliver]);

    const fieldKeyDown = useCallback<WedgeScanner['fieldKeyDown']>(
        (event, restore) => {
            if (!enabled) return;
            const now = Date.now();
            const burst = fieldBurst.current;
            // keydown comes before the character lands, so this is the value
            // the person left in the field before the scanner started typing.
            if (now - burst.lastKeyAt > WEDGE_GAP_MS) burst.before = event.currentTarget.value;
            const fed = feed(burst, event, now, WEDGE_GAP_MS);
            // A short burst in a field is somebody typing a short number.
            if (fed?.kind !== 'code') return;
            event.preventDefault();
            restore(burst.before);
            event.currentTarget.blur();
            // A copy: a listener's scan may mount or unmount another hook.
            for (const listener of [...fieldScanListeners]) listener(fed.code, now);
        },
        [enabled],
    );

    return { fieldKeyDown, notice: notices ? notice : null };
}
