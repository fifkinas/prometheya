/**
 * The dialogs that are open right now, in the order they opened.
 *
 * Module scope on purpose: dialogs nest (a confirm on top of the dossier), and
 * the page beneath is frozen by the first one and released by the last. A
 * per-instance flag would have the confirm hand the whole panel back the
 * moment it closed, with the dossier still standing over it.
 *
 * A stack rather than a counter, because keyboard events belong to the top
 * dialog alone. Every open Modal listens on `document`, and `stopPropagation`
 * does not stop the other listeners on the same node — so one Escape used to
 * close the photo lightbox AND the dossier under it in the same keypress.
 *
 * Its own module rather than a constant inside `Modal.tsx` since «Ю-7»: the
 * self-update (`lib/appUpdate.ts`) never reloads a page while a dialog is
 * open, so it reads the count and hears every change, and a component file
 * exporting plain functions would break Fast Refresh for the Modal itself.
 *
 * Closing is closed («Р-27i» i-2). A Modal whose `isOpen` turned false stays
 * drawn for its exit (140 ms, the drawer 200), but it leaves this stack the
 * moment the close is asked for — its effect is keyed on `isOpen`, so the
 * cleanup runs before the exit starts. The page is live again, the focus is
 * back on the opener, the dialog beneath answers Escape, and the self-update
 * does not wait for a picture that is only fading.
 */
const stack: symbol[] = [];
const listeners = new Set<() => void>();

const notify = () => {
    for (const listener of listeners) listener();
};

export const dialogStack = {
    push(token: symbol): void {
        stack.push(token);
        notify();
    },
    /** splice, not pop: dialogs may close out of order. */
    remove(token: symbol): void {
        const at = stack.indexOf(token);
        if (at === -1) return;
        stack.splice(at, 1);
        notify();
    },
    top(): symbol | undefined {
        return stack[stack.length - 1];
    },
    get size(): number {
        return stack.length;
    },
};

/** How many dialogs stand over the page right now. */
export const openDialogCount = (): number => stack.length;

/** Called after every open and close; returns the unsubscribe. */
export function subscribeDialogs(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
}
