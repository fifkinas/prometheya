import { useEffect, useSyncExternalStore } from 'react';

/**
 * Whether the person page (`/panel/people/<id>`) opens for this session —
 * lent to the drawer by the panel while it is mounted («Р-27d» 3d-1, R4).
 *
 * The drawer is one component for the whole application, mounted above the
 * router's screens, and it learns about the page from the server's `page`
 * flag (`access_control_panel`). Inside the panel the page opens for
 * everybody whose «Люди» opens — the group leader and HR reach it without the
 * door, as they reached the HR card it replaces — so the panel says so here,
 * and the drawer offers «Відкрити сторінку» on either answer. Nothing is
 * widened: the page draws only what the same rights drew on the card, and
 * every save on it meets the same server refusals.
 *
 * A store outside React for the same reason as `profileFooter.ts`: the panel
 * writes from an effect, and a provider's setState there would re-render the
 * whole router for nothing.
 */
let opens = false;
const listeners = new Set<() => void>();

function subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
}

function set(next: boolean): void {
    if (opens === next) return;
    opens = next;
    for (const listener of listeners) listener();
}

/** Whether the screen under the drawer says the person page opens. */
export function usePersonPageOpens(): boolean {
    return useSyncExternalStore(
        subscribe,
        () => opens,
        () => false,
    );
}

/** Say whether the person page opens, while the calling screen is mounted. */
export function useLendPersonPage(open: boolean): void {
    useEffect(() => {
        set(open);
        return () => set(false);
    }, [open]);
}

/** The person page's address. */
export function personPagePath(workerId: number): string {
    return `/panel/people/${workerId}`;
}
