/**
 * Dropping row heights that belong to a layout the page has left.
 *
 * A virtualizer caches how tall each row measured and clears that cache for
 * almost nothing — not for a zoom, not for a resize, not for a column reflow.
 * Rows below the fold then keep heights from the old layout and the list's
 * total height stops matching its contents.
 *
 * Unlike the placement itself, this IS provable in jsdom: it turns on a width
 * comparison, not on real geometry.
 */
import { act, render, screen } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useVirtualScaleReset } from './useVirtualScaleReset';

/**
 * The global stub in test/setup.ts deliberately never fires. These tests need
 * to drive the callback, so they install a stub that hands it back.
 */
let observerCallbacks: ResizeObserverCallback[] = [];
let observed: Element[] = [];
let disconnects = 0;

/** What getBoundingClientRect should claim the list is currently wide. */
let elementWidth = 0;

function Harness({
    measure,
    onRescale,
    enabled = true,
}: {
    measure: () => void;
    onRescale?: (ratio: number) => void;
    enabled?: boolean;
}) {
    const ref = useRef<HTMLDivElement>(null);
    useVirtualScaleReset(ref, { measure }, onRescale, enabled);
    return <div ref={ref} data-testid="list" />;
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
    elementWidth = 0;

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

    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(
        () => ({ width: elementWidth, height: 0, top: 0 }) as DOMRect,
    );
});

afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

describe('useVirtualScaleReset', () => {
    it('drops the measured heights when the list changes width', () => {
        elementWidth = 600;
        const measure = vi.fn();
        const onRescale = vi.fn();
        render(<Harness measure={measure} onRescale={onRescale} />);

        // Zooming out doubles the list's width in CSS pixels. Every height
        // cached at 600 belongs to a layout that no longer exists.
        elementWidth = 1200;
        fireObservers();

        expect(measure).toHaveBeenCalledTimes(1);
        expect(onRescale).toHaveBeenCalledWith(2);
    });

    it('watches the list itself, not the document body', () => {
        elementWidth = 600;
        render(<Harness measure={vi.fn()} />);

        // The width of THIS element is what decides how tall its rows come
        // out; the body's size is a different question, asked by a different
        // hook.
        expect(observed).toEqual([screen.getByTestId('list')]);
    });

    it('ignores a reflow that leaves the width alone', () => {
        elementWidth = 600;
        const measure = vi.fn();
        render(<Harness measure={measure} onRescale={vi.fn()} />);

        // The container grows taller as its own rows are measured, which wakes
        // this observer every time. Without the width guard that is an endless
        // measure/render loop.
        for (let i = 0; i < 5; i++) fireObservers();

        expect(measure).not.toHaveBeenCalled();
    });

    it('treats sub-pixel jitter as no change', () => {
        elementWidth = 600;
        const measure = vi.fn();
        render(<Harness measure={measure} onRescale={vi.fn()} />);

        // Fractional layout under browser zoom jitters by fractions of a pixel
        // indefinitely; that is noise, not a reflow.
        elementWidth = 600.3;
        fireObservers();

        expect(measure).not.toHaveBeenCalled();
    });

    it('does not rescale when the list is measured for the first time', () => {
        // Mounted before layout: width 0. Growing out of nothing is the list
        // appearing, and a ratio against zero is not a number.
        elementWidth = 0;
        const measure = vi.fn();
        const onRescale = vi.fn();
        render(<Harness measure={measure} onRescale={onRescale} />);

        elementWidth = 600;
        fireObservers();

        expect(measure).not.toHaveBeenCalled();
        expect(onRescale).not.toHaveBeenCalled();

        // ...and from there on it behaves normally.
        elementWidth = 300;
        fireObservers();

        expect(measure).toHaveBeenCalledTimes(1);
        expect(onRescale).toHaveBeenCalledWith(0.5);
    });

    it('works without a rescale callback', () => {
        elementWidth = 400;
        const measure = vi.fn();
        render(<Harness measure={measure} />);

        // AdminDashboard estimates with a constant, so it passes none.
        elementWidth = 800;
        fireObservers();

        expect(measure).toHaveBeenCalledTimes(1);
    });

    it('stays inert while the list is not on screen', () => {
        elementWidth = 600;
        const measure = vi.fn();
        render(<Harness measure={measure} enabled={false} />);

        expect(observed).toEqual([]);

        elementWidth = 1200;
        fireObservers();
        expect(measure).not.toHaveBeenCalled();
    });

    it('disconnects the observer when the list goes away', () => {
        elementWidth = 600;
        const { unmount } = render(<Harness measure={vi.fn()} />);
        unmount();

        expect(disconnects).toBe(1);
    });
});
