import { useSyncExternalStore } from 'react';

import { useManagementSession } from '@/features/auth/hooks/useManagementSession';

/**
 * The one session hook of «Панель».
 *
 * `useManagementSession` with no right required: the panel's door is not a
 * right any more but the question «does anything open?», answered by the
 * registry. Everything else is that hook's, unchanged — the promotion screen,
 * «Прив'яжіть Telegram», the way home for a session that is gone. The backend
 * decides; this only reads.
 */
export function usePanelSession() {
    return useManagementSession();
}

export type PanelSession = ReturnType<typeof usePanelSession>;

const COARSE = '(pointer: coarse)';

function subscribe(onChange: () => void): () => void {
    if (typeof window.matchMedia !== 'function') return () => undefined;
    const query = window.matchMedia(COARSE);
    query.addEventListener('change', onChange);
    return () => query.removeEventListener('change', onChange);
}

const readCoarse = (): boolean =>
    typeof window.matchMedia === 'function' && window.matchMedia(COARSE).matches;

/** A finger for a pointer: the foreman's wall tablet, a phone. */
export function useCoarsePointer(): boolean {
    return useSyncExternalStore(subscribe, readCoarse, () => false);
}
