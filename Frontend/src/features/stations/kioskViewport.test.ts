import { beforeEach, describe, expect, it } from 'vitest';

import { KIOSK_CLASS, KIOSK_VIEWPORT, applyKioskViewport } from './kioskViewport';

const INDEX_HTML_VIEWPORT = 'width=device-width, initial-scale=1.0, viewport-fit=cover';

function meta() {
    return document.querySelector('meta[name="viewport"]')!;
}

beforeEach(() => {
    document.head.innerHTML = `<meta name="viewport" content="${INDEX_HTML_VIEWPORT}">`;
    document.documentElement.classList.remove(KIOSK_CLASS);
});

describe('the kiosk locks zoom on its own screens only («СК-17»)', () => {
    it('sets maximum-scale=1 and user-scalable=no', () => {
        // A fixed screen sized to its content: a pinch only pushed «Брак» off
        // the glass and left the shared screen zoomed for the next worker.
        applyKioskViewport();

        const content = meta().getAttribute('content')!;
        expect(content).toMatch(/maximum-scale=1/);
        expect(content).toMatch(/user-scalable=no/);
        expect(content).toBe(KIOSK_VIEWPORT);
    });

    it('still claims the full width and the notch area', () => {
        applyKioskViewport();
        expect(meta().getAttribute('content')).toMatch(/width=device-width/);
        expect(meta().getAttribute('content')).toMatch(/viewport-fit=cover/);
    });

    it('puts the kiosk class on <html> and takes it off on teardown', () => {
        const teardown = applyKioskViewport();
        expect(document.documentElement).toHaveClass(KIOSK_CLASS);

        teardown();
        expect(document.documentElement).not.toHaveClass(KIOSK_CLASS);
    });

    it('adds the PWA meta tags and removes them on teardown', () => {
        const teardown = applyKioskViewport();
        expect(document.querySelector('meta[name="apple-mobile-web-app-capable"]')).not.toBeNull();

        teardown();
        expect(document.querySelector('meta[name="apple-mobile-web-app-capable"]')).toBeNull();
    });

    it('restores exactly what index.html had, so the phone and the office keep zoom', () => {
        const teardown = applyKioskViewport();
        teardown();
        expect(meta().getAttribute('content')).toBe(INDEX_HTML_VIEWPORT);
        expect(meta().getAttribute('content')).not.toMatch(/user-scalable/);
    });

    it('does nothing to the viewport when there is no tag at all', () => {
        document.head.innerHTML = '';
        expect(() => applyKioskViewport()()).not.toThrow();
    });
});
