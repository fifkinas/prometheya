import { useEffect, useSyncExternalStore, type ReactNode } from 'react';

/**
 * One extra action in the drawer's footer, lent by the screen that is open
 * under it («Р-27» pass 3).
 *
 * The drawer is one component for the whole application and knows nothing of
 * the screen beneath it, but the foreman's «Явка» had an act on the card it
 * replaced — «Архівувати», where a foreman stands when somebody stops coming
 * in («Ш-3»). So that screen lends the act while it is mounted, and the drawer
 * draws it beside «Закрити». A store outside React rather than state in the
 * provider: the lender writes from an effect, and a provider's setState there
 * would re-render the whole router for nothing.
 */
export type FooterAction = (workerId: number) => ReactNode;

let current: FooterAction | null = null;
const listeners = new Set<() => void>();

function subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
}

function set(next: FooterAction | null): void {
    current = next;
    for (const listener of listeners) listener();
}

/** The act the open screen lends, or null. */
export function useFooterAction(): FooterAction | null {
    return useSyncExternalStore(
        subscribe,
        () => current,
        () => null,
    );
}

/** Lend `action` to the drawer while the calling screen is mounted. */
export function useLendFooterAction(action: FooterAction | null): void {
    useEffect(() => {
        set(action);
        return () => {
            if (current === action) set(null);
        };
    }, [action]);
}
