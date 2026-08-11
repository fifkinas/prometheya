import { useState, useEffect } from 'react';

import { log } from '@/lib/log';

/**
 * `useState` mirrored into localStorage.
 *
 * `sanitize` runs once, on the value read back from storage, before the first
 * render. Use it for state that must not survive a reload verbatim — a kiosk
 * reloaded mid-print would otherwise come back showing a PRINTING screen whose
 * job no longer exists. Doing it here rather than in a mount effect also avoids
 * rendering the stale value for one frame first.
 */
export function usePersistentState<T>(
    key: string,
    defaultValue: T,
    sanitize?: (stored: T) => T,
): [T, React.Dispatch<React.SetStateAction<T>>] {
    const [state, setState] = useState<T>(() => {
        try {
            const item = window.localStorage.getItem(key);
            if (item === null) return defaultValue;

            let parsed: T;
            try {
                parsed = JSON.parse(item) as T;
            } catch {
                // Older builds wrote raw strings rather than JSON. Those entries
                // are still in browsers on the shop floor, so a parse failure
                // means "legacy value", not "corrupt" — take it as-is instead of
                // throwing the user back to the default.
                parsed = item as unknown as T;
            }
            return sanitize ? sanitize(parsed) : parsed;
        } catch (error) {
            log.error(`Failed to read localStorage key ${key}`, error);
            return defaultValue;
        }
    });

    useEffect(() => {
        try {
            if (state !== undefined) {
                window.localStorage.setItem(key, JSON.stringify(state));
            }
        } catch (error) {
            log.error(`Failed to write localStorage key ${key}`, error);
        }
    }, [key, state]);

    return [state, setState];
}
