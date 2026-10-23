import { create } from 'zustand';

/**
 * "A new version is available" — without a native `confirm()`.
 *
 * The service worker is registered in `lib/appUpdate.ts` before React mounts,
 * so it cannot reach the toast provider; a store outside React bridges the
 * two: the worker hands over the way to apply the new build, and a normal
 * component renders the fallback banner.
 *
 * Since «Ю-7» the app applies a waiting build by itself at the first safe
 * moment, so `announce` only remembers it — it no longer shows the banner.
 * The banner (`needRefresh`) is raised by `nag` after `UPDATE_NAG_MS` of
 * waiting without a safe moment, and «Пізніше» (`dismiss`) puts it off for
 * another such stretch, counted from `dismissedAt`.
 *
 * A browser-modal `confirm()` would block the whole page, and on the wall
 * tablet it could appear over a print in progress, where the only visible
 * options are "OK" and "Cancel" with no context.
 */
interface AppUpdateState {
    /** The fallback banner is showing. */
    needRefresh: boolean;
    /**
     * Applies the new build now: asks a waiting worker to take over, or
     * reloads a tab another tab has already moved to the new worker.
     */
    applyUpdate: (() => void) | null;
    /** When «Пізніше» was last pressed; the next nag counts from here. */
    dismissedAt: number | null;
    announce: (apply: () => void) => void;
    nag: () => void;
    dismiss: () => void;
}

export const useAppUpdate = create<AppUpdateState>((set) => ({
    needRefresh: false,
    applyUpdate: null,
    dismissedAt: null,
    announce: (apply) => set({ applyUpdate: apply }),
    nag: () => set({ needRefresh: true }),
    dismiss: () => set({ needRefresh: false, dismissedAt: Date.now() }),
}));

/** How long «Оновити зараз» waits for the service worker to fetch the new build. */
export const SW_UPDATE_WAIT_MS = 10_000;

/**
 * «Оновити зараз» under «Сайт оновлено до версії …» («Ю», decision 7; the
 * wording of «Ю-7»).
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
