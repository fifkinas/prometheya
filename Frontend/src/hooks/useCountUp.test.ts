import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useCountUp } from './useCountUp';

/* Deterministic clock: rAF callbacks queue up and run only when the test
   advances time, so every sample point of the animation is observable. */

let now = 0;
let nextFrameId = 1;
let pending: Map<number, FrameRequestCallback>;
let reducedMotion = false;

/** Advance the clock and run every frame that was queued before the step. */
const stepFrames = (ms: number) => {
    act(() => {
        now += ms;
        const frames = Array.from(pending.values());
        pending.clear();
        for (const frame of frames) frame(now);
    });
};

beforeEach(() => {
    now = 0;
    nextFrameId = 1;
    pending = new Map();
    reducedMotion = false;

    vi.stubGlobal(
        'matchMedia',
        vi.fn().mockImplementation((query: string) => ({
            matches: reducedMotion,
            media: query,
            addEventListener: () => undefined,
            removeEventListener: () => undefined,
        })),
    );
    vi.stubGlobal('requestAnimationFrame', (frame: FrameRequestCallback) => {
        const id = nextFrameId++;
        pending.set(id, frame);
        return id;
    });
    vi.stubGlobal('cancelAnimationFrame', (id: number) => {
        pending.delete(id);
    });
    vi.spyOn(performance, 'now').mockImplementation(() => now);
});

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

describe('useCountUp', () => {
    it('jumps straight to the target under reduced motion — no tween', () => {
        reducedMotion = true;
        const { result, rerender } = renderHook(({ target }) => useCountUp(target), {
            initialProps: { target: 0 },
        });

        rerender({ target: 100 });

        // One frame carries the jump (the lint bars a synchronous setState in
        // the effect body); no intermediate value ever renders after it.
        stepFrames(0);
        expect(result.current).toBe(100);
        expect(pending.size).toBe(0);
    });

    it('animates monotonically toward a larger target', () => {
        const { result, rerender } = renderHook(({ target }) => useCountUp(target), {
            initialProps: { target: 0 },
        });
        rerender({ target: 100 });

        const samples: number[] = [];
        // 7 × 100 ms > the 600 ms duration, so the run completes.
        for (let i = 0; i < 7; i++) {
            stepFrames(100);
            samples.push(result.current);
        }

        for (let i = 1; i < samples.length; i++) {
            expect(samples[i]).toBeGreaterThanOrEqual(samples[i - 1]!);
        }
        expect(result.current).toBe(100);
    });

    it('starts from the previous value on a second change, not from zero', () => {
        const { result, rerender } = renderHook(({ target }) => useCountUp(target), {
            initialProps: { target: 0 },
        });
        rerender({ target: 100 });
        for (let i = 0; i < 7; i++) stepFrames(100);
        expect(result.current).toBe(100);

        // A refetch bumps the number: the tick continues from 100, not 0.
        rerender({ target: 150 });
        stepFrames(100);
        expect(result.current).toBeGreaterThanOrEqual(100);
        expect(result.current).toBeLessThan(150);

        for (let i = 0; i < 6; i++) stepFrames(100);
        expect(result.current).toBe(150);
    });

    it('cancels the pending frame on unmount', () => {
        const { rerender, unmount } = renderHook(({ target }) => useCountUp(target), {
            initialProps: { target: 0 },
        });
        rerender({ target: 100 });
        expect(pending.size).toBe(1);

        unmount();

        // The cleanup cancelled the queued frame — nothing left to fire, so no
        // state update can hit the unmounted hook (and no act warning).
        expect(pending.size).toBe(0);
    });
});
