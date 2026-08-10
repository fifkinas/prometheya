import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { KIOSK_VIEWPORT, applyKioskViewport, requestZoomReset } from './kioskViewport';

const INDEX_HTML_VIEWPORT = 'width=device-width, initial-scale=1.0';

function meta() {
    return document.querySelector('meta[name="viewport"]')!;
}

beforeEach(() => {
    document.head.innerHTML = `<meta name="viewport" content="${INDEX_HTML_VIEWPORT}">`;
});

afterEach(() => {
    vi.useRealTimers();
});

describe('the kiosk no longer locks zoom', () => {
    it('sets no maximum-scale and no user-scalable=no', () => {
        // This is the whole point: Lighthouse held /tablet at 89 on
        // accessibility, and WCAG 1.4.4 exists for the people standing at a
        // wall-mounted tablet who cannot move closer to read it.
        applyKioskViewport();

        const content = meta().getAttribute('content')!;
        expect(content).not.toMatch(/user-scalable\s*=\s*no/);
        expect(content).not.toMatch(/maximum-scale/);
    });

    it('still claims the full width and the notch area', () => {
        applyKioskViewport();
        expect(meta().getAttribute('content')).toBe(KIOSK_VIEWPORT);
    });

    it('adds the PWA meta tags and removes them on teardown', () => {
        const teardown = applyKioskViewport();
        expect(document.querySelector('meta[name="apple-mobile-web-app-capable"]')).not.toBeNull();

        teardown();
        expect(document.querySelector('meta[name="apple-mobile-web-app-capable"]')).toBeNull();
    });

    it('restores exactly what index.html had, not its own default', () => {
        // Leaving the kiosk must not carry kiosk viewport rules onto the phone
        // cabinet or the director's screen.
        const teardown = applyKioskViewport();
        teardown();
        expect(meta().getAttribute('content')).toBe(INDEX_HTML_VIEWPORT);
    });
});

describe('requestZoomReset', () => {
    it('clamps to 1x so the browser drops the current scale', () => {
        vi.useFakeTimers();
        applyKioskViewport();

        requestZoomReset();
        expect(meta().getAttribute('content')).toMatch(/maximum-scale=1/);
    });

    it('always takes the clamp back off', () => {
        // The failure this must never produce is a tablet left permanently
        // clamped -- that is the exact accessibility problem being removed.
        vi.useFakeTimers();
        applyKioskViewport();

        requestZoomReset();
        vi.advanceTimersByTime(400);

        expect(meta().getAttribute('content')).toBe(KIOSK_VIEWPORT);
    });

    it('restores even when no animation frame is ever served', () => {
        // A backgrounded tab gets no frames, so the timer is the one that has to
        // finish the job.
        vi.useFakeTimers();
        const rAF = vi.spyOn(globalThis, 'requestAnimationFrame').mockImplementation(() => 0);
        applyKioskViewport();

        requestZoomReset();
        expect(meta().getAttribute('content')).toMatch(/maximum-scale=1/);

        vi.advanceTimersByTime(300);
        expect(meta().getAttribute('content')).toBe(KIOSK_VIEWPORT);

        rAF.mockRestore();
    });

    it('restores only once, whichever path runs first', () => {
        vi.useFakeTimers();
        applyKioskViewport();

        requestZoomReset();
        vi.advanceTimersByTime(1000);
        // A second restore must not re-apply a stale value over a later change.
        meta().setAttribute('content', 'width=device-width, initial-scale=2');
        vi.advanceTimersByTime(1000);

        expect(meta().getAttribute('content')).toBe('width=device-width, initial-scale=2');
    });

    it('leaves an already-clamped viewport alone', () => {
        // Something else is managing the scale; restoring a value we did not set
        // is how you strand a device in the wrong state.
        meta().setAttribute('content', 'width=device-width, maximum-scale=1, user-scalable=no');

        requestZoomReset();

        expect(meta().getAttribute('content')).toBe(
            'width=device-width, maximum-scale=1, user-scalable=no',
        );
    });

    it('does nothing when there is no viewport tag at all', () => {
        document.head.innerHTML = '';
        expect(() => requestZoomReset()).not.toThrow();
    });
});
