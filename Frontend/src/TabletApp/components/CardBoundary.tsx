import { Component } from 'react';
import type { ErrorInfo, ReactNode } from 'react';
import * as Sentry from '@sentry/react';

import { log } from '@/lib/log';

interface Props {
    /** The card's own title, as the person sees it above the card. */
    name: string;
    /** What stands in the card's place instead of the sentence with its button. */
    fallback?: ReactNode;
    children: ReactNode;
}

interface State {
    failed: boolean;
}

/**
 * One card's crash stays inside the card («Ш-5», 16.10.2026).
 *
 * `ErrorBoundary` beside this file is the last line for the whole screen. On
 * 16.10.2026 ≈ 12:20 one card of «Система» threw in render and that last line
 * was the only one there was: the panel went to «Системний збій» for a single
 * card's TypeError. This one is drawn around each card instead, so the card
 * that broke says so and the others keep working. Reported the same way.
 */
export class CardBoundary extends Component<Props, State> {
    public override state: State = { failed: false };

    public static getDerivedStateFromError(): Partial<State> {
        return { failed: true };
    }

    public override componentDidCatch(error: Error, errorInfo: ErrorInfo) {
        log.warn(`Card «${this.props.name}» crashed:`, error, errorInfo);
        Sentry.captureException(error, {
            contexts: { react: { componentStack: errorInfo.componentStack } },
            tags: { boundary: 'card', card: this.props.name },
        });
    }

    public override render() {
        if (!this.state.failed) return this.props.children;
        if (this.props.fallback !== undefined) return this.props.fallback;
        return (
            <div
                role="alert"
                className="flex flex-col items-start gap-3 rounded-lg border border-danger/30 bg-surface p-6 text-sm text-ink"
            >
                <p>Картка «{this.props.name}» не відкрилася - перезавантажте сторінку</p>
                <button
                    type="button"
                    onClick={() => window.location.reload()}
                    className="rounded-md bg-accent px-4 py-2 text-base font-semibold text-on-accent"
                >
                    Перезавантажити сторінку
                </button>
            </div>
        );
    }
}
