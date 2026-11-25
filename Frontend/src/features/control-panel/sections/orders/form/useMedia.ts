import { useSyncExternalStore } from 'react';

/**
 * A media query as React state («У-9a»). The order form decides two things by
 * it that CSS alone cannot: whether the search takes the focus when the page
 * opens (a mouse, not a finger — D2), and whether a list renders as a table or
 * as blocks under 640 px (D12, amendment C) without drawing both.
 */

/** A phone in a hand — Tailwind's `sm` read as a device (`docs/frontend.md` «Responsive contract»). */
export const PHONE = '(max-width: 639px)';
/** A mouse or a trackpad: the search may take the focus on open. */
export const FINE_POINTER = '(pointer: fine)';

const read = (query: string): boolean =>
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia(query).matches;

export function useMedia(query: string): boolean {
    return useSyncExternalStore(
        (onChange) => {
            if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
                return () => undefined;
            }
            const list = window.matchMedia(query);
            list.addEventListener('change', onChange);
            return () => list.removeEventListener('change', onChange);
        },
        () => read(query),
        () => false,
    );
}

export const matchesNow = read;
