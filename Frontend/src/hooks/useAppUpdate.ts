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
