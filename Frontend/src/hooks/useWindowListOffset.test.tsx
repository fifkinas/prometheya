/**
 * The number that decides where a window-virtualized list is painted.
 *
 * When it drifts from the container's real position, every row moves by the
 * difference: the roster reads as an empty card with the people far above or
 * below it. That is what browser zoom did to «Персонал та явка», because the
 * offset was read from `offsetTop` and refreshed only on `resize`.
 */
import { act, render, screen } from '@testing-library/react';
import { useEffect, useRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useWindowListOffset } from './useWindowListOffset';

/**
 * The global stub in test/setup.ts deliberately never fires. These tests need
 * to drive the callback, so they install a stub that hands it back.
 */
let observerCallbacks: ResizeObserverCallback[] = [];
let observed: Element[] = [];
let disconnects = 0;

/** How far down the page getBoundingClientRect should claim the element is. */
let elementTop = 0;

/**
 * `onCommit` fires after every commit — an effect with no dependency array.
 * That is how the loop guard is asserted: a settled layout must stop producing
 * commits no matter how often the observer wakes up.
 */
function Harness({ enabled = true, onCommit }: { enabled?: boolean; onCommit?: () => void }) {
    const ref = useRef<HTMLDivElement>(null);
    const offset = useWindowListOffset(ref, enabled);
    useEffect(() => {
        onCommit?.();
    });
    return (
        <div ref={ref} data-testid="offset">
            {offset}
        </div>
    );
}

/** Wake the observer the way a real reflow would, inside React's act scope. */
const fireObservers = () => {
    act(() => {
        for (const cb of observerCallbacks) cb([], {} as ResizeObserver);
    });
};

beforeEach(() => {
    observerCallbacks = [];
    observed = [];
    disconnects = 0;
    elementTop = 0;
    window.scrollY = 0;

    vi.stubGlobal(
        'ResizeObserver',
        class {
            constructor(cb: ResizeObserverCallback) {
                observerCallbacks.push(cb);
            }
            observe(target: Element) {
                observed.push(target);
            }
            unobserve() {}
            disconnect() {
                disconnects += 1;
            }
        },
    );

    // jsdom reports zero geometry for everything, so the position under test
    // has to come from here.
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(
        () => ({ top: elementTop, height: 0 }) as DOMRect,
    );
});

afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

describe('useWindowListOffset', () => {
    it('measures from the document, adding the page scroll', () => {
        elementTop = 400;
        window.scrollY = 1200;

        render(<Harness />);

        // 1600, not 400: the virtualizer works in document coordinates, and a
        // viewport-relative number would place the list wherever it was first
        // measured from.
        expect(screen.getByTestId('offset')).toHaveTextContent('1600');
    });

    it('watches the document body, not the list element', () => {
        render(<Harness />);

        // What moves the list is everything ABOVE it. Observing the list
        // itself would only report its own height, which is not the question.
        expect(observed).toEqual([document.body]);
    });

    it('re-measures when the layout above the list reflows', () => {
        elementTop = 900;
        render(<Harness />);
        expect(screen.getByTestId('offset')).toHaveTextContent('900');

        // The counters rewrapped, the chart loaded, the page was zoomed —
        // none of which fires a window resize.
        elementTop = 520;
        fireObservers();

        expect(screen.getByTestId('offset')).toHaveTextContent('520');
    });

    it('re-measures on a window resize as well', () => {
        elementTop = 300;
        render(<Harness />);

        elementTop = 340;
        act(() => {
            window.dispatchEvent(new Event('resize'));
        });

        expect(screen.getByTestId('offset')).toHaveTextContent('340');
    });

    it('stops committing once the position has settled', () => {
        elementTop = 700;
        const onCommit = vi.fn();
        render(<Harness onCommit={onCommit} />);

        // The list's own container grows as its rows get measured, which
        // changes the height of <body> and wakes this observer. Without the
        // equality guard that is an endless render loop, so what matters is
        // that repeated wake-ups cost nothing.
        fireObservers();
        const settled = onCommit.mock.calls.length;

        for (let i = 0; i < 5; i++) fireObservers();

        expect(onCommit).toHaveBeenCalledTimes(settled);
        expect(screen.getByTestId('offset')).toHaveTextContent('700');
    });

    it('treats a sub-pixel difference as no movement', () => {
        elementTop = 500;
        const onCommit = vi.fn();
        render(<Harness onCommit={onCommit} />);
        fireObservers();
        const settled = onCommit.mock.calls.length;

        // Fractional layout under browser zoom jitters by fractions of a pixel
        // indefinitely; that is noise, not a move.
        elementTop = 500.2;
        for (let i = 0; i < 5; i++) fireObservers();

        expect(onCommit).toHaveBeenCalledTimes(settled);
        expect(screen.getByTestId('offset')).toHaveTextContent('500');
    });

    it('stays inert while the list is not on screen', () => {
        elementTop = 800;
        render(<Harness enabled={false} />);

        expect(observed).toEqual([]);
        expect(screen.getByTestId('offset')).toHaveTextContent('0');
    });

    it('disconnects the observer when the list goes away', () => {
        const { unmount } = render(<Harness />);
        unmount();

        expect(disconnects).toBe(1);
    });
});
