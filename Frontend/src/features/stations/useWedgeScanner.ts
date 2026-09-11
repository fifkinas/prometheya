import { useCallback, useEffect, useRef } from 'react';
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
 * - more than 120 ms between two keys starts the buffer over (a scanner types
 *   a whole label in a few milliseconds; a person cannot);
 * - Enter ends it, and fewer than six characters is not a label;
 * - a key aimed at an editable element is the person typing there, and is
 *   left alone — the manual serial field and the unlock password among them;
 * - the same serial again inside 1.5 s is the trigger held a moment too long,
 *   and is dropped rather than recorded twice.
 *
 * The Enter that ends a scan has its default prevented. After a tap on
 * «Готово» that button keeps the focus, and the scanner's Enter would press it
 * again for the next unit.
 *
 * A field that wants the scanner back while it holds the focus — the manual
 * serial field, which a worker taps into and walks away from — passes its
 * keys to `fieldKeyDown` (review of 11.09.2026). The same rule reads them
 * there, so a burst that lands in the field is a scan with the field put back
 * as it was, and a person typing slowly is still a person typing.
 */

export const WEDGE_GAP_MS = 120;
export const WEDGE_MIN_LENGTH = 6;
export const WEDGE_REPEAT_MS = 1500;

interface WedgeScannerOptions {
    enabled: boolean;
    onScan: (code: string) => void;
}

export interface WedgeScanner {
    /**
     * For an editable field's onKeyDown. When the key is the Enter that ends a
     * scanner burst, the Enter is kept from submitting the form, `restore` gets
     * the value the field held before the burst began, the field gives the
     * focus back, and the code goes to `onScan` like any other scan.
     */
    fieldKeyDown: (
        event: ReactKeyboardEvent<HTMLInputElement>,
        restore: (before: string) => void,
    ) => void;
}

interface Burst {
    text: string;
    lastKeyAt: number;
}

type KeyLike = Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'altKey'>;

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

/** One key into a burst: the code when this key is the Enter that completes one. */
function feed(burst: Burst, event: KeyLike, now: number): string | null {
    if (now - burst.lastKeyAt > WEDGE_GAP_MS) burst.text = '';
    burst.lastKeyAt = now;

    if (event.key === 'Enter') {
        const code = burst.text;
        burst.text = '';
        return code.length >= WEDGE_MIN_LENGTH ? code : null;
    }

    // One printable character. Shift is a key of its own and says nothing; a
    // chord with Ctrl or Alt is a shortcut, not a label.
    if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
        burst.text += event.key;
    }
    return null;
}

export function useWedgeScanner({ enabled, onScan }: WedgeScannerOptions): WedgeScanner {
    // Kept out of the listener's effect: a caller passing a fresh arrow on
    // every render must not detach and re-attach the listener, which would
    // empty the buffer in the middle of a burst.
    const onScanRef = useRef(onScan);
    useEffect(() => {
        onScanRef.current = onScan;
    }, [onScan]);

    // One repeat filter for the document and the field alike: a trigger held
    // too long is one scan whichever of the two read it.
    const lastRef = useRef({ code: '', at: Number.NEGATIVE_INFINITY });
    const fieldBurst = useRef({ text: '', lastKeyAt: 0, before: '' });

    const deliver = useCallback((code: string, now: number) => {
        const last = lastRef.current;
        if (code === last.code && now - last.at < WEDGE_REPEAT_MS) return;
        lastRef.current = { code, at: now };
        onScanRef.current(code);
    }, []);

    useEffect(() => {
        if (!enabled) return;

        const burst: Burst = { text: '', lastKeyAt: 0 };

        const onKeyDown = (event: KeyboardEvent) => {
            if (isEditableTarget(event.target)) return;
            const now = Date.now();
            const code = feed(burst, event, now);
            if (code === null) return;
            event.preventDefault();
            deliver(code, now);
        };

        // Capture phase: the scan is recognised before anything under the
        // focus has had a chance to act on the Enter.
        document.addEventListener('keydown', onKeyDown, true);
        return () => document.removeEventListener('keydown', onKeyDown, true);
    }, [enabled, deliver]);

    const fieldKeyDown = useCallback<WedgeScanner['fieldKeyDown']>(
        (event, restore) => {
            if (!enabled) return;
            const now = Date.now();
            const burst = fieldBurst.current;
            // keydown comes before the character lands, so this is the value
            // the person left in the field before the scanner started typing.
            if (now - burst.lastKeyAt > WEDGE_GAP_MS) burst.before = event.currentTarget.value;
            const code = feed(burst, event, now);
            if (code === null) return;
            event.preventDefault();
            restore(burst.before);
            event.currentTarget.blur();
            deliver(code, now);
        },
        [enabled, deliver],
    );

    return { fieldKeyDown };
}
