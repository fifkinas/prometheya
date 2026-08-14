import { useEffect, useRef, useState } from 'react';

const DURATION_MS = 600;
/** Same curve as --ease-swift, evaluated numerically. */
const easeSwift = (t: number) => 1 - Math.pow(1 - t, 3);

const prefersReducedMotion = () =>
    typeof window !== 'undefined' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/**
 * Animates toward `target` from the previously rendered value, so a refetch
 * ticks (47 → 49) instead of replaying from zero. Under reduced motion or in
 * a hidden tab it jumps straight to `target` on the next frame — no tween.
 * (The jump rides a rAF callback rather than a bare setState because the
 * set-state-in-effect lint bars synchronous setState in an effect body.)
 */
export function useCountUp(target: number): number {
    const [value, setValue] = useState(target);
    const fromRef = useRef(target);
    const frameRef = useRef(0);

    useEffect(() => {
        if (target === fromRef.current) return;
        if (prefersReducedMotion() || document.hidden) {
            fromRef.current = target;
            frameRef.current = requestAnimationFrame(() => setValue(target));
            return () => cancelAnimationFrame(frameRef.current);
        }

        const from = fromRef.current;
        const start = performance.now();

        const tick = (now: number) => {
            const t = Math.min((now - start) / DURATION_MS, 1);
            const next = Math.round(from + (target - from) * easeSwift(t));
            setValue(next);
            if (t < 1) frameRef.current = requestAnimationFrame(tick);
            else fromRef.current = target;
        };

        frameRef.current = requestAnimationFrame(tick);
        return () => cancelAnimationFrame(frameRef.current);
    }, [target]);

    return value;
}
