import { Component } from 'react';
import type { ErrorInfo, ReactNode } from 'react';
import { XCircle } from 'lucide-react';
import * as Sentry from '@sentry/react';

import { log } from '@/lib/log';

interface Props {
    children: ReactNode;
}

interface State {
    hasError: boolean;
    /**
     * The Sentry event id, shown to the worker as a reference.
     *
     * The screen used to print `error.message` instead. That is an English
     * technical string on an otherwise Ukrainian screen, it means nothing to
     * anyone on the shop floor, and it is the wrong thing to publish on a wall
     * display in any case. A short reference someone can read out over the phone
     * is what actually gets the crash looked at.
     */
    eventId: string | null;
}

/**
 * Last line of defence for a React crash, and the only place one becomes visible.
 *
 * It used to say «Ми вже зафіксували помилку» — we have logged this — while
 * `componentDidCatch` did nothing but `console.error`. Nobody reads a kiosk's
 * console, so every crash on the shop floor was lost, and the screen said
 * otherwise. Telling the user something false about the system is worse than
 * saying nothing, so either the claim or the reporting had to go; the reporting
 * is the useful half.
 */
export class ErrorBoundary extends Component<Props, State> {
    public override state: State = {
        hasError: false,
        eventId: null,
    };

    public static getDerivedStateFromError(): Partial<State> {
        return { hasError: true };
    }

    public override componentDidCatch(error: Error, errorInfo: ErrorInfo) {
        log.warn('Uncaught error:', error, errorInfo);

        // Sentry is a no-op without VITE_SENTRY_DSN (see main.tsx), and
        // captureException still returns an id in that case. It is only ever
        // displayed, so an id nobody can look up costs nothing.
        const eventId = Sentry.captureException(error, {
            contexts: { react: { componentStack: errorInfo.componentStack } },
            tags: { boundary: 'root', route: window.location.pathname },
        });
        this.setState({ eventId });
    }

    public override render() {
        if (this.state.hasError) {
            return (
                <div
                    role="alert"
                    className="flex h-screen w-full flex-col items-center justify-center bg-canvas p-6 text-center text-ink"
                >
                    <div className="max-w-md rounded-lg border border-danger/30 bg-surface p-8 shadow-2xl">
                        <div
                            aria-hidden="true"
                            className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-full bg-surface-raised text-danger"
                        >
                            <XCircle size={40} />
                        </div>
                        <h1 className="mb-2 text-2xl font-semibold text-danger">
                            Системний збій
                        </h1>
                        <p className="mb-6 text-ink-muted">
                            Щось пішло не так. Натисніть кнопку, щоб продовжити роботу.
                        </p>

                        {this.state.eventId && (
                            <div className="mb-6 rounded-md bg-canvas p-4">
                                <p className="mb-1 overline">
                                    Код помилки для адміністратора
                                </p>
                                <code className="select-all break-all font-mono text-sm text-ink">
                                    {this.state.eventId}
                                </code>
                            </div>
                        )}

                        <button
                            onClick={() => window.location.reload()}
                            className="rounded-md bg-accent px-8 py-4 font-semibold text-on-accent transition-transform active:scale-95"
                        >
                            Перезавантажити систему
                        </button>
                    </div>
                </div>
            );
        }

        return this.props.children;
    }
}
