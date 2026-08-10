import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import * as Sentry from '@sentry/react';
import { ErrorBoundary } from './ErrorBoundary';

vi.mock('@sentry/react', () => ({
    captureException: vi.fn(() => 'abc123def456'),
}));

function Exploding(): never {
    throw new Error('printer queue exploded');
}

describe('ErrorBoundary', () => {
    beforeEach(() => {
        // React logs the caught error itself; silenced so a passing run is readable.
        vi.spyOn(console, 'error').mockImplementation(() => {});
    });

    afterEach(() => {
        vi.restoreAllMocks();
        vi.mocked(Sentry.captureException).mockClear();
    });

    it('renders its children when nothing throws', () => {
        render(
            <ErrorBoundary>
                <p>ЗМІНА АКТИВНА</p>
            </ErrorBoundary>,
        );
        expect(screen.getByText('ЗМІНА АКТИВНА')).toBeTruthy();
    });

    it('reports the crash to Sentry', () => {
        // The screen has always claimed «Ми вже зафіксували помилку». For a whole
        // phase that was untrue: componentDidCatch only wrote to a console nobody
        // reads on a wall-mounted tablet, so every shop-floor crash was lost.
        render(
            <ErrorBoundary>
                <Exploding />
            </ErrorBoundary>,
        );
        expect(Sentry.captureException).toHaveBeenCalledOnce();
    });

    it('sends the component stack and the route with the report', () => {
        render(
            <ErrorBoundary>
                <Exploding />
            </ErrorBoundary>,
        );
        // captureException's second argument is a union of a Scope and several
        // hint shapes, so it needs narrowing to the one this call passes.
        const [, hint] = vi.mocked(Sentry.captureException).mock.calls[0]!;
        const context = hint as {
            contexts?: { react?: { componentStack?: string } };
            tags?: Record<string, string>;
        };
        expect(context.contexts?.react?.componentStack).toBeTruthy();
        expect(context.tags?.route).toBe(window.location.pathname);
    });

    it('shows the worker a reference code instead of the raw error message', () => {
        // A worker cannot act on "printer queue exploded", and it is the wrong
        // thing to publish on a display the whole shop can see. An id someone can
        // read out to an administrator is what gets the crash looked at.
        render(
            <ErrorBoundary>
                <Exploding />
            </ErrorBoundary>,
        );
        expect(screen.getByText('abc123def456')).toBeTruthy();
        expect(screen.queryByText(/printer queue exploded/)).toBeNull();
    });

    it('announces itself to assistive technology', () => {
        render(
            <ErrorBoundary>
                <Exploding />
            </ErrorBoundary>,
        );
        expect(screen.getByRole('alert')).toBeTruthy();
    });

    it('offers a way out of the crashed state', () => {
        render(
            <ErrorBoundary>
                <Exploding />
            </ErrorBoundary>,
        );
        expect(screen.getByRole('button', { name: /Перезавантажити систему/i })).toBeTruthy();
    });
});
