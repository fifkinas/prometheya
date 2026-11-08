import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import ScanFlash from './ScanFlash';
import type { ScanFlashEvent } from './scanFlashCue';

const REFUSAL = 'Цей виріб ще не зварений. Спершу зварювання.';

function flash(): HTMLElement | null {
    return screen.queryByTestId('scan-flash');
}

/** The system setting «reduce motion», as the browser reports it. */
function reduceMotion(reduce: boolean) {
    vi.spyOn(window, 'matchMedia').mockImplementation(
        (query: string) =>
            ({
                matches: reduce && query === '(prefers-reduced-motion: reduce)',
                media: query,
                onchange: null,
                addEventListener: () => {},
                removeEventListener: () => {},
                addListener: () => {},
                removeListener: () => {},
                dispatchEvent: () => false,
            }) as MediaQueryList,
    );
}

describe('ScanFlash («СК-14»)', () => {
    beforeEach(() => {
        vi.useFakeTimers();
        reduceMotion(false);
    });

    afterEach(() => {
        vi.useRealTimers();
    });

    it('draws nothing before the first scan', () => {
        render(<ScanFlash event={null} />);
        expect(flash()).toBeNull();
    });

    it('turns the screen green at half strength on an accepted scan, fades it and takes it away', () => {
        render(<ScanFlash event={{ id: 1, tone: 'accepted', text: null }} />);

        const overlay = flash();
        expect(overlay).toHaveAttribute('data-tone', 'accepted');
        expect(overlay).toHaveClass('fixed', 'inset-0', 'pointer-events-none', 'bg-success');
        // Half strength: the owner's note on the round-2 clip (07.11.2026).
        expect(overlay).toHaveClass('opacity-50');
        // It never takes a tap and never covers a dialog.
        expect(overlay).toHaveAttribute('aria-hidden', 'true');
        expect(overlay?.className).toContain('z-[999997]');

        act(() => void vi.advanceTimersByTime(150));
        expect(flash()).toHaveAttribute('data-step', 'rest');
        expect(flash()).toHaveClass('opacity-0', 'transition-opacity');

        act(() => void vi.advanceTimersByTime(600));
        expect(flash()).toBeNull();
    });

    it('turns the screen red on a refusal with the sentence on it, then dims and keeps the sentence up', () => {
        render(<ScanFlash event={{ id: 1, tone: 'refused', text: REFUSAL }} />);

        expect(flash()).toHaveAttribute('data-tone', 'refused');
        expect(flash()).toHaveTextContent(REFUSAL);
        const sentence = screen.getByText(REFUSAL);
        expect(sentence).toHaveClass('text-white', 'text-st-title', 'bg-danger-solid');

        act(() => void vi.advanceTimersByTime(250));
        expect(flash()).toHaveAttribute('data-step', 'rest');
        // The sentence stays readable while the red under it dims.
        expect(screen.getByText(REFUSAL)).toBeInTheDocument();
        expect(flash()?.querySelector('.opacity-30')).not.toBeNull();

        // «Р-27»: the wash thins to a trace, the sentence stays until the next scan.
        act(() => void vi.advanceTimersByTime(1750));
        expect(flash()).toHaveAttribute('data-step', 'settled');
        expect(flash()?.querySelector('div')?.className).toContain('opacity-[0.08]');
        expect(screen.getByText(REFUSAL)).toBeInTheDocument();
        act(() => void vi.advanceTimersByTime(60_000));
        expect(flash()).toHaveAttribute('data-step', 'settled');
    });

    it('goes when the station takes the refusal down', () => {
        const { rerender } = render(
            <ScanFlash event={{ id: 1, tone: 'refused', text: REFUSAL }} />,
        );
        act(() => void vi.advanceTimersByTime(5_000));
        expect(flash()).not.toBeNull();
        rerender(<ScanFlash event={null} />);
        expect(flash()).toBeNull();
    });

    it('holds the solid colour for the whole time under reduced motion, with no fade', () => {
        reduceMotion(true);
        render(<ScanFlash event={{ id: 1, tone: 'accepted', text: null }} />);

        act(() => void vi.advanceTimersByTime(700));
        expect(flash()).toHaveAttribute('data-step', 'solid');
        expect(flash()).toHaveClass('opacity-50');
        expect(flash()).not.toHaveClass('transition-opacity');

        act(() => void vi.advanceTimersByTime(50));
        expect(flash()).toBeNull();
    });

    it('steps the red without a fade under reduced motion', () => {
        reduceMotion(true);
        render(<ScanFlash event={{ id: 1, tone: 'refused', text: REFUSAL }} />);

        act(() => void vi.advanceTimersByTime(250));
        expect(flash()).toHaveAttribute('data-step', 'rest');
        // The transition classes are motion-safe only: under reduced motion
        // the browser applies none of them, and the wash changes in a step.
        const wash = flash()?.querySelector('.opacity-30');
        expect(wash?.className).not.toMatch(/(^|\s)transition-opacity/);

        act(() => void vi.advanceTimersByTime(1750));
        expect(flash()).toHaveAttribute('data-step', 'settled');
    });

    it('starts over from solid when the next scan answers', () => {
        const first: ScanFlashEvent = { id: 1, tone: 'accepted', text: null };
        const { rerender } = render(<ScanFlash event={first} />);
        act(() => void vi.advanceTimersByTime(700));
        expect(flash()).toHaveAttribute('data-step', 'rest');

        rerender(<ScanFlash event={{ id: 2, tone: 'refused', text: REFUSAL }} />);
        expect(flash()).toHaveAttribute('data-tone', 'refused');
        expect(flash()).toHaveAttribute('data-step', 'solid');

        // The first event's timers are gone with it: the red keeps its own clock.
        act(() => void vi.advanceTimersByTime(1999));
        expect(flash()).toHaveAttribute('data-step', 'rest');
        act(() => void vi.advanceTimersByTime(1));
        expect(flash()).toHaveAttribute('data-step', 'settled');
    });

    it('flashes again for the same refusal scanned twice', () => {
        const { rerender } = render(
            <ScanFlash event={{ id: 1, tone: 'refused', text: REFUSAL }} />,
        );
        act(() => void vi.advanceTimersByTime(2000));
        expect(flash()).toHaveAttribute('data-step', 'settled');

        rerender(<ScanFlash event={{ id: 2, tone: 'refused', text: REFUSAL }} />);
        expect(flash()).toHaveAttribute('data-step', 'solid');
    });
});
