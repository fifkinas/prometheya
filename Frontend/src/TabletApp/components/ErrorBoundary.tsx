import { Component } from 'react';
import type { ErrorInfo, ReactNode } from 'react';

interface Props {
    children: ReactNode;
}

interface State {
    hasError: boolean;
    error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
    public state: State = {
        hasError: false,
        error: null
    };

    public static getDerivedStateFromError(error: Error): State {
        return { hasError: true, error };
    }

    public componentDidCatch(error: Error, errorInfo: ErrorInfo) {
        console.error('Uncaught error:', error, errorInfo);
        // Тут в майбутньому ми підключимо Sentry для відправки логів у Telegram
    }

    public render() {
        if (this.state.hasError) {
            return (
                <div className="flex h-screen w-full flex-col items-center justify-center bg-gray-900 p-6 text-center text-white">
                    <div className="rounded-3xl border border-red-500/30 bg-gray-800 p-8 shadow-2xl">
                        <div className="mb-4 text-6xl">🔥</div>
                        <h1 className="mb-2 text-2xl font-black uppercase text-red-500">Системний збій</h1>
                        <p className="mb-6 text-gray-400">Щось пішло не так. Ми вже зафіксували помилку.</p>

                        <div className="mb-6 max-w-md rounded-xl bg-gray-900 p-4 text-left text-sm text-red-400 overflow-auto">
                            <code>{this.state.error?.message}</code>
                        </div>

                        <button
                            onClick={() => window.location.reload()}
                            className="rounded-xl bg-yellow-500 px-8 py-4 font-black uppercase text-black transition-transform active:scale-95"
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