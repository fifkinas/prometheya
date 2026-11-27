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

    it('turns the screen red on a refusal with the sentence on it, then dims, holds a trace and ends', () => {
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

        // «Р-27»: the wash thins to a trace with the sentence still up.
        act(() => void vi.advanceTimersByTime(1750));
        expect(flash()).toHaveAttribute('data-step', 'settled');
        expect(flash()?.querySelector('div')?.className).toContain('opacity-[0.08]');
        expect(screen.getByText(REFUSAL)).toBeInTheDocument();
        // «Р-27p» (P-163 D1): this pin said «stays» until the next scan; the
        // card and the trace now leave together eight seconds from the scan.
        act(() => void vi.advanceTimersByTime(5_900));
        expect(flash()).toHaveAttribute('data-step', 'settled');
        act(() => void vi.advanceTimersByTime(100));
        expect(flash()).toBeNull();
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
        // The same eight seconds, ended in a step.
        act(() => void vi.advanceTimersByTime(6000));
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

    describe('«Р-27p»: the refusal card ends, a touch takes it down', () => {
        const refused = (id = 1): ScanFlashEvent => ({ id, tone: 'refused', text: REFUSAL });

        it('is still up at 7.9 s and gone at 8 s', () => {
            render(<ScanFlash event={refused()} />);
            act(() => void vi.advanceTimersByTime(7_900));
            expect(flash()).not.toBeNull();
            act(() => void vi.advanceTimersByTime(100));
            expect(flash()).toBeNull();
        });

        it('takes a touch anywhere after the solid quarter-second, and none before it', () => {
            render(<ScanFlash event={refused()} />);
            // A finger already on its way when the scan lands: the red stays.
            act(() => void vi.advanceTimersByTime(200));
            act(() => void window.dispatchEvent(new Event('pointerdown')));
            expect(flash()).not.toBeNull();

            act(() => void vi.advanceTimersByTime(50));
            act(() => void window.dispatchEvent(new Event('pointerdown')));
            expect(flash()).toBeNull();
        });

        it('lets the touch through: the layer takes no input and the press is never cancelled', () => {
            render(<ScanFlash event={refused()} />);
            expect(flash()).toHaveClass('pointer-events-none');
            act(() => void vi.advanceTimersByTime(250));
            const press = new Event('pointerdown', { cancelable: true });
            act(() => void window.dispatchEvent(press));
            expect(press.defaultPrevented).toBe(false);
            expect(flash()).toBeNull();
        });

        it('closes on Escape and never on a key the scanner types', () => {
            render(<ScanFlash event={refused()} />);
            act(() => void vi.advanceTimersByTime(300));
            act(() => void window.dispatchEvent(new KeyboardEvent('keydown', { key: '7' })));
            act(() => void window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' })));
            expect(flash()).not.toBeNull();
            act(() => void window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })));
            expect(flash()).toBeNull();
        });

        it('restarts the clock on a new event', () => {
            const { rerender } = render(<ScanFlash event={refused(1)} />);
            act(() => void vi.advanceTimersByTime(7_000));
            rerender(<ScanFlash event={refused(2)} />);
            expect(flash()).toHaveAttribute('data-step', 'solid');
            // The first event's end does not take the second one down.
            act(() => void vi.advanceTimersByTime(1_500));
            expect(flash()).not.toBeNull();
            act(() => void vi.advanceTimersByTime(6_400));
            expect(flash()).not.toBeNull();
            act(() => void vi.advanceTimersByTime(100));
            expect(flash()).toBeNull();
        });

        it('leaves an accepted flash alone: a touch does not shorten the green', () => {
            render(<ScanFlash event={{ id: 1, tone: 'accepted', text: null }} />);
            act(() => void vi.advanceTimersByTime(100));
            act(() => void window.dispatchEvent(new Event('pointerdown')));
            expect(flash()).toHaveAttribute('data-tone', 'accepted');
            act(() => void vi.advanceTimersByTime(650));
            expect(flash()).toBeNull();
        });
    });

    describe('«Р-27p»: the neutral card of the printer’s test label', () => {
        const neutral: ScanFlashEvent = { id: 1, tone: 'neutral', text: null };

        it('draws no wash, says the scanner works and leaves at 4 s', () => {
            render(<ScanFlash event={neutral} />);
            const overlay = flash();
            expect(overlay).toHaveAttribute('data-tone', 'neutral');
            expect(overlay).toHaveClass('pointer-events-none');
            expect(overlay?.querySelector('.bg-danger-solid, .bg-success')).toBeNull();
            expect(overlay).not.toHaveClass('bg-success');
            expect(screen.getByText('Сканер працює')).toBeInTheDocument();
            expect(screen.getByText('Це тестова етикетка принтера, не виріб.')).toBeInTheDocument();

            act(() => void vi.advanceTimersByTime(3_999));
            expect(flash()).not.toBeNull();
            act(() => void vi.advanceTimersByTime(1));
            expect(flash()).toBeNull();
        });

        it('goes on a touch', () => {
            render(<ScanFlash event={neutral} />);
            act(() => void vi.advanceTimersByTime(300));
            act(() => void window.dispatchEvent(new Event('pointerdown')));
            expect(flash()).toBeNull();
        });
    });
});
