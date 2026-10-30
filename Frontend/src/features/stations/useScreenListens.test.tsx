import { useRef } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from 'vitest';

import { DEAF_AFTER_MS, NOT_LISTENING, useScreenListens } from './useScreenListens';

/** A station root of its own, drawing the line the way StationApp does. */
function Station() {
    const root = useRef<HTMLDivElement>(null);
    const { listening } = useScreenListens(root);
    return (
        <div ref={root} tabIndex={-1} data-testid="root">
            <button type="button">Готово</button>
            {!listening && <p role="alert">{NOT_LISTENING}</p>}
        </div>
    );
}

describe('useScreenListens («СК-26»)', () => {
    let focused = true;
    let windowFocus: MockInstance<() => void>;

    beforeEach(() => {
        vi.useFakeTimers();
        focused = true;
        vi.spyOn(document, 'hasFocus').mockImplementation(() => focused);
        windowFocus = vi.spyOn(window, 'focus').mockImplementation(() => undefined);
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.restoreAllMocks();
    });

    function loseFocus() {
        focused = false;
        act(() => {
            window.dispatchEvent(new Event('blur'));
        });
    }

    it('asks the window for the focus once on load', () => {
        render(<Station />);
        expect(windowFocus).toHaveBeenCalledTimes(1);
    });

    it('says nothing while the page holds the focus', () => {
        render(<Station />);
        act(() => {
            vi.advanceTimersByTime(10_000);
        });
        expect(screen.queryByRole('alert')).toBeNull();
    });

    it('says the screen is not listening once the focus has been gone for two seconds', () => {
        render(<Station />);
        loseFocus();
        act(() => {
            vi.advanceTimersByTime(DEAF_AFTER_MS - 100);
        });
        expect(screen.queryByRole('alert')).toBeNull();
        act(() => {
            vi.advanceTimersByTime(200);
        });
        expect(screen.getByRole('alert')).toHaveTextContent(NOT_LISTENING);
    });

    it('catches a page that never had the focus, with no blur to tell it', () => {
        focused = false;
        render(<Station />);
        act(() => {
            vi.advanceTimersByTime(DEAF_AFTER_MS * 2);
        });
        expect(screen.getByRole('alert')).toHaveTextContent(NOT_LISTENING);
    });

    it('draws no line for a focus that only passed through for a moment', () => {
        render(<Station />);
        loseFocus();
        act(() => {
            vi.advanceTimersByTime(500);
        });
        focused = true;
        act(() => {
            window.dispatchEvent(new Event('focus'));
        });
        act(() => {
            vi.advanceTimersByTime(10_000);
        });
        expect(screen.queryByRole('alert')).toBeNull();
    });

    it('takes the line away the moment the focus is back', () => {
        render(<Station />);
        loseFocus();
        act(() => {
            vi.advanceTimersByTime(DEAF_AFTER_MS * 2);
        });
        expect(screen.getByRole('alert')).toBeInTheDocument();
        focused = true;
        act(() => {
            window.dispatchEvent(new Event('focus'));
        });
        expect(screen.queryByRole('alert')).toBeNull();
    });

    it('asks for the focus and focuses the station root on a press anywhere', () => {
        render(<Station />);
        loseFocus();
        act(() => {
            vi.advanceTimersByTime(DEAF_AFTER_MS * 2);
        });
        windowFocus.mockImplementation(() => {
            focused = true;
        });
        windowFocus.mockClear();

        fireEvent.click(screen.getByRole('button', { name: 'Готово' }));

        expect(windowFocus).toHaveBeenCalled();
        expect(document.activeElement).toBe(screen.getByTestId('root'));
        expect(screen.queryByRole('alert')).toBeNull();
    });

    it('takes no press while the page is listening', () => {
        render(<Station />);
        windowFocus.mockClear();
        fireEvent.pointerDown(screen.getByRole('button', { name: 'Готово' }));
        expect(windowFocus).not.toHaveBeenCalled();
    });
});
