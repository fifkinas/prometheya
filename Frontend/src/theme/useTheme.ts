import { useCallback, useEffect, useSyncExternalStore } from 'react';

export type ThemeChoice = 'dark' | 'light' | 'system';
export type ResolvedTheme = 'dark' | 'light';

const STORAGE_KEY = 'prometheya-theme';

/**
 * The application's theme.
 *
 * Held outside React (in localStorage plus an attribute on <html>) because it
 * has to be applied BEFORE the first paint -- otherwise every load flashes a
 * dark screen before the light one. That is why the subscription goes through
 * useSyncExternalStore rather than ordinary state.
 */

const listeners = new Set<() => void>();

function notify() {
    listeners.forEach((l) => l());
}

export function readStoredChoice(): ThemeChoice {
    try {
        const raw = localStorage.getItem(STORAGE_KEY);
        if (raw === 'dark' || raw === 'light' || raw === 'system') return raw;
    } catch {
        // Private mode or blocked storage is no reason to crash.
    }
    return 'system';
}

export function systemPrefers(): ResolvedTheme {
    if (typeof window === 'undefined' || !window.matchMedia) return 'dark';
    return window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
}

export function resolveTheme(choice: ThemeChoice): ResolvedTheme {
    return choice === 'system' ? systemPrefers() : choice;
}

/**
 * Sets the theme on <html>. Called both from React and from the script that
 * runs before hydration (see applyThemeEarly).
 */
export function applyTheme(choice: ThemeChoice, animate = false) {
    const resolved = resolveTheme(choice);
    const root = document.documentElement;

    // The cross-fade is enabled only for the duration of the change itself;
    // otherwise the class would sit there permanently and slow every other
    // animation. Never under reduced motion («Р-27i» i-2): a transition
    // collapsed to 0.01 ms still paints one frame of the old colours, and the
    // new theme should simply stand in the next frame.
    const reduceMotion =
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (animate && !reduceMotion) {
        root.classList.add('theme-transition');
        window.setTimeout(() => root.classList.remove('theme-transition'), 250);
    }

    root.setAttribute('data-theme', resolved);
    root.style.colorScheme = resolved;
}

export function setThemeChoice(choice: ThemeChoice) {
    try {
        localStorage.setItem(STORAGE_KEY, choice);
    } catch {
        // Saving failed -- the theme still applies for this session.
    }
    applyTheme(choice, true);
    notify();
}

/** Called once at startup, before React renders. */
export function applyThemeEarly() {
    applyTheme(readStoredChoice(), false);
}

function subscribe(listener: () => void) {
    listeners.add(listener);

    // If "match the system" is selected, watch the system switch.
    const mq = window.matchMedia?.('(prefers-color-scheme: light)');
    const onSystemChange = () => {
        if (readStoredChoice() === 'system') {
            applyTheme('system', true);
            notify();
        }
    };
    mq?.addEventListener('change', onSystemChange);

    // A theme changed in another tab has to arrive here too.
    const onStorage = (e: StorageEvent) => {
        if (e.key === STORAGE_KEY) {
            applyTheme(readStoredChoice(), true);
            notify();
        }
    };
    window.addEventListener('storage', onStorage);

    return () => {
        listeners.delete(listener);
        mq?.removeEventListener('change', onSystemChange);
        window.removeEventListener('storage', onStorage);
    };
}

function getSnapshot(): ThemeChoice {
    return readStoredChoice();
}

export function useTheme() {
    const choice = useSyncExternalStore(subscribe, getSnapshot, (): ThemeChoice => 'dark');
    const resolved = resolveTheme(choice);

    // A safety net: if the attribute went missing (after an HMR reload, say).
    useEffect(() => {
        if (document.documentElement.getAttribute('data-theme') !== resolved) {
            applyTheme(choice, false);
        }
    }, [choice, resolved]);

    const setTheme = useCallback((next: ThemeChoice) => setThemeChoice(next), []);

    const toggle = useCallback(() => {
        setThemeChoice(resolveTheme(readStoredChoice()) === 'dark' ? 'light' : 'dark');
    }, []);

    return { choice, resolved, setTheme, toggle };
}
