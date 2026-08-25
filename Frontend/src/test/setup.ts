import '@testing-library/jest-dom/vitest';
import { afterEach, vi } from 'vitest';
import { cleanup } from '@testing-library/react';

afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
});

// Not every test lives in jsdom: the index.css parser runs in the node
// environment, where there is no window to patch — and patching it would fail.
if (typeof window !== 'undefined') {
    // jsdom does not implement matchMedia, and the theme reads it on first load
    // to respect the operating system's setting.
    Object.defineProperty(window, 'matchMedia', {
        writable: true,
        value: (query: string) => ({
            matches: false,
            media: query,
            onchange: null,
            addEventListener: () => {},
            removeEventListener: () => {},
            addListener: () => {},
            removeListener: () => {},
            dispatchEvent: () => false,
        }),
    });

    // jsdom does not implement ResizeObserver, and the Tabs sliding indicator
    // attaches one to keep the thumb aligned when the tab strip resizes. The
    // stub never fires: geometry is 0 in jsdom anyway, and the ARIA contract
    // the tests exercise does not depend on the thumb.
    if (typeof globalThis.ResizeObserver === 'undefined') {
        globalThis.ResizeObserver = class {
            observe() {}
            unobserve() {}
            disconnect() {}
        };
    }

    // jsdom implements no scrolling at all, so Element.scrollIntoView does not
    // exist and any code that keeps something in view throws instead. Two
    // screens do that on purpose — the roster jump on «Огляд» and the keyboard
    // cursor in the global search — and neither is asking anything of the DOM
    // that a test could check anyway.
    if (typeof Element.prototype.scrollIntoView !== 'function') {
        Element.prototype.scrollIntoView = () => {};
    }

    // Modal moves focus inward through requestAnimationFrame; jsdom provides it
    // but guarantees no frame, so we call back immediately and keep the tests
    // independent of timing.
    window.requestAnimationFrame = (cb: FrameRequestCallback) => {
        cb(0);
        return 0;
    };
    window.cancelAnimationFrame = () => {};

    // This jsdom build exposes no localStorage at all. Without it three things
    // the app leans on could not be tested: usePersistentState (every kiosk
    // screen), the theme toggle, and zustand's persist middleware. Each is
    // wrapped in try/catch, so their tests would have passed while silently
    // exercising the failure path instead of the real one.
    if (typeof globalThis.localStorage === 'undefined') {
        const makeStorage = (): Storage => {
            const map = new Map<string, string>();
            return {
                get length() {
                    return map.size;
                },
                key: (i: number) => [...map.keys()][i] ?? null,
                getItem: (k: string) => (map.has(k) ? map.get(k)! : null),
                setItem: (k: string, v: string) => void map.set(k, v),
                removeItem: (k: string) => void map.delete(k),
                clear: () => map.clear(),
            };
        };

        for (const name of ['localStorage', 'sessionStorage'] as const) {
            Object.defineProperty(window, name, {
                configurable: true,
                writable: true,
                value: makeStorage(),
            });
        }
    }
}
