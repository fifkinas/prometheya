import { create } from 'zustand';

/**
 * "A new version is available" — without a native `confirm()`.
 *
 * `registerSW` runs in main.tsx before React mounts, so it cannot reach the
 * toast provider; that is why this one dialog survived the sweep that replaced
 * the other thirty-odd. A store outside React bridges the two: the service
 * worker sets the flag, and a normal component renders the prompt.
 *
 * It matters more than a style nit here. A browser-modal `confirm()` blocks the
 * whole page, and on the wall tablet it can appear over a print in progress,
 * where the only visible options are "OK" and "Cancel" with no context.
 */
interface AppUpdateState {
    needRefresh: boolean;
    /** Set by main.tsx once the service worker reports a waiting version. */
    applyUpdate: (() => void) | null;
    announce: (apply: () => void) => void;
    dismiss: () => void;
}

export const useAppUpdate = create<AppUpdateState>((set) => ({
    needRefresh: false,
    applyUpdate: null,
    announce: (apply) => set({ needRefresh: true, applyUpdate: apply }),
    dismiss: () => set({ needRefresh: false }),
}));

/** How long «Перезавантажити» waits for the service worker to fetch the new build. */
export const SW_UPDATE_WAIT_MS = 10_000;

/**
 * «Перезавантажити» under «Сайт оновлено до версії …» («Ю», decision 7).
 *
 * A plain reload is not enough on a PWA: the service worker answers it from
 * its cache with the OLD build, and only then notices the new one. So: a new
 * build already waiting is applied; otherwise the worker is asked to look now,
 * and the build it finds is applied the moment it announces itself. Without a
 * worker (a dev server, a browser without one), or when none turns up in time,
 * the page is reloaded.
 */
export async function reloadToNewVersion(
    reload: () => void = () => window.location.reload(),
): Promise<void> {
    const waiting = useAppUpdate.getState().applyUpdate;
    if (waiting) {
        waiting();
        return;
    }
    try {
        const registration = await navigator.serviceWorker?.getRegistration();
        if (registration) {
            const applied = new Promise<boolean>((resolve) => {
                // Both run only after this block has finished, so `timer` and
                // `stop` exist by the time either is called.
                const finish = (found: boolean) => {
                    clearTimeout(timer);
                    stop();
                    resolve(found);
                };
                const stop = useAppUpdate.subscribe((state) => {
                    if (!state.applyUpdate) return;
                    finish(true);
                    state.applyUpdate();
                });
                const timer = setTimeout(() => finish(false), SW_UPDATE_WAIT_MS);
            });
            await registration.update();
            if (await applied) return;
        }
    } catch {
        // Fall through to the plain reload: it is never worse than staying.
    }
    reload();
}
