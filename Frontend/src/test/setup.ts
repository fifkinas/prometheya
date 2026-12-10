import '@testing-library/jest-dom/vitest';
import { afterEach, vi } from 'vitest';
import { cleanup, configure } from '@testing-library/react';

/**
 * How long `findBy*` and `waitFor` keep looking before they give up.
 *
 * One second is the library's default, and it measures the RUNNER rather than
 * the screen. On 12.09.2026 the full suite (150 files, one worker per core)
 * failed inside «Налаштування звуку» twice in a row and on a DIFFERENT test
 * each time, while that file on its own passed 39 of 39 — the signature of a
 * clock, not of a defect. The card chains two requests: the voices are only
 * fetched once the settings have answered that there is an ElevenLabs key, so
 * the voice button waits on two resolved queries and two renders, and a loaded
 * machine spends more than a second getting there.
 *
 * `testTimeout` in vitest.config.ts does not cover this — it bounds the whole
 * test, while every `findBy*` inside it still gives up after its own second.
 * Five seconds is the same trade that timeout made on 11.09.2026: a screen
 * that genuinely never renders still fails, with the same element dump, only
 * later.
 */
configure({ asyncUtilTimeout: 5000 });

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

    // jsdom has no media pipeline: `play()` answers «Not implemented» on the
    // console and returns nothing. Every station plays a tone on every scan
    // («СК-1»), so every station test would print that line; the stub answers
    // as a browser that allowed playback does. A test that needs to see the
    // calls stubs `Audio` itself (VoicePicker, scanSound).
    HTMLMediaElement.prototype.play = () => Promise.resolve();
    HTMLMediaElement.prototype.pause = () => {};

    // jsdom does not implement `window.focus()` either and says so on the
    // console. Every station page asks for the focus on load («СК-26»), so
    // every station test would print that line; a test that needs the call
    // spies on it.
    window.focus = () => {};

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
    // (Node 25 and later shadow jsdom's with a global of their own that is
    // undefined without `--localstorage-file`; CI's Node 24 has jsdom's.)
    if (typeof globalThis.localStorage === 'undefined') {
        // A class, not a plain object, and put up as `Storage` as well: a test
        // that makes the store refuse spies on `Storage.prototype`, and must
        // reach the store the app actually holds rather than jsdom's unused one.
        class MemoryStorage {
            readonly #map = new Map<string, string>();
            get length() {
                return this.#map.size;
            }
            key(i: number) {
                return [...this.#map.keys()][i] ?? null;
            }
            getItem(k: string) {
                return this.#map.get(k) ?? null;
            }
            setItem(k: string, v: string) {
                this.#map.set(k, v);
            }
            removeItem(k: string) {
                this.#map.delete(k);
            }
            clear() {
                this.#map.clear();
            }
        }

        Object.defineProperty(globalThis, 'Storage', {
            configurable: true,
            writable: true,
            value: MemoryStorage,
        });
        for (const name of ['localStorage', 'sessionStorage'] as const) {
            Object.defineProperty(window, name, {
                configurable: true,
                writable: true,
                value: new MemoryStorage(),
            });
        }
    }
}
