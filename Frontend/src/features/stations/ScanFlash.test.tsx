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

    it('turns the screen solid green on an accepted scan, fades it and takes it away', () => {
        render(<ScanFlash event={{ id: 1, tone: 'accepted', text: null }} />);

        const overlay = flash();
        expect(overlay).toHaveAttribute('data-tone', 'accepted');
        expect(overlay).toHaveClass('fixed', 'inset-0', 'pointer-events-none', 'bg-success');
        expect(overlay).toHaveClass('opacity-100');
        // It never takes a tap and never covers a dialog.
        expect(overlay).toHaveAttribute('aria-hidden', 'true');
        expect(overlay?.className).toContain('z-[999997]');

        act(() => void vi.advanceTimersByTime(150));
        expect(flash()).toHaveAttribute('data-step', 'rest');
        expect(flash()).toHaveClass('opacity-0', 'transition-opacity');

        act(() => void vi.advanceTimersByTime(600));
        expect(flash()).toBeNull();
    });

    it('turns the screen red on a refusal with the sentence on it, then dims and goes', () => {
        render(<ScanFlash event={{ id: 1, tone: 'refused', text: REFUSAL }} />);

        expect(flash()).toHaveAttribute('data-tone', 'refused');
        expect(flash()).toHaveTextContent(REFUSAL);
        const sentence = screen.getByText(REFUSAL);
        expect(sentence).toHaveClass('text-white', 'text-4xl', 'bg-danger-solid');

        act(() => void vi.advanceTimersByTime(250));
        expect(flash()).toHaveAttribute('data-step', 'rest');
        // The sentence stays readable while the red under it dims.
        expect(screen.getByText(REFUSAL)).toBeInTheDocument();
        expect(flash()?.querySelector('.opacity-35')).not.toBeNull();

        act(() => void vi.advanceTimersByTime(1500));
        expect(flash()).toBeNull();
    });

    it('holds the solid colour for the whole time under reduced motion, with no fade', () => {
        reduceMotion(true);
        render(<ScanFlash event={{ id: 1, tone: 'accepted', text: null }} />);

        act(() => void vi.advanceTimersByTime(700));
        expect(flash()).toHaveAttribute('data-step', 'solid');
        expect(flash()).toHaveClass('opacity-100');
        expect(flash()).not.toHaveClass('transition-opacity');

        act(() => void vi.advanceTimersByTime(50));
        expect(flash()).toBeNull();
    });

    it('holds the red solid under reduced motion for the refusal’s whole time', () => {
        reduceMotion(true);
        render(<ScanFlash event={{ id: 1, tone: 'refused', text: REFUSAL }} />);

        act(() => void vi.advanceTimersByTime(1700));
        expect(flash()).toHaveAttribute('data-step', 'solid');
        expect(flash()?.querySelector('.opacity-35')).toBeNull();

        act(() => void vi.advanceTimersByTime(50));
        expect(flash()).toBeNull();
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
        act(() => void vi.advanceTimersByTime(1749));
        expect(flash()).not.toBeNull();
        act(() => void vi.advanceTimersByTime(1));
        expect(flash()).toBeNull();
    });

    it('flashes again for the same refusal scanned twice', () => {
        const { rerender } = render(
            <ScanFlash event={{ id: 1, tone: 'refused', text: REFUSAL }} />,
        );
        act(() => void vi.advanceTimersByTime(1750));
        expect(flash()).toBeNull();

        rerender(<ScanFlash event={{ id: 2, tone: 'refused', text: REFUSAL }} />);
        expect(flash()).toHaveAttribute('data-step', 'solid');
    });
});
