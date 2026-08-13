import { useState } from 'react';
import { Ban, CheckCircle2, ShieldQuestion, XCircle } from 'lucide-react';

import { foremanApi } from '@/api/foreman.api';
import { Button, Card, Spinner } from '@/components/ui';

/**
 * The second factor: the page the Telegram link opens.
 *
 * Rebuilt for Phase 5. This was the only screen in the project styled entirely
 * with inline `style` objects — including inline hover handlers and a
 * duplicated <style> block re-declaring keyframes that already live in
 * index.css. None of it could follow the theme, and the whole card was invisible
 * to a keyboard.
 */
/** The confirmation token from the link sent over Telegram. */
const readSessionFromUrl = () => new URLSearchParams(window.location.search).get('session');

export default function ForemanConfirm() {
    // The page URL is known on the first render, so it is read lazily rather than
    // in an effect: the screen used to show a "Підтвердити" button before it
    // turned out that the link carried no token at all.
    const [sessionId] = useState<string | null>(readSessionFromUrl);
    const [status, setStatus] = useState<'prompt' | 'loading' | 'success' | 'denied' | 'error'>(
        () => (readSessionFromUrl() ? 'prompt' : 'error'),
    );
    const [errorMessage, setErrorMessage] = useState<string>(() =>
        readSessionFromUrl() ? '' : 'Невірне посилання. Сесію не знайдено.',
    );

    const handleConfirm = async () => {
        if (!sessionId) return;

        setStatus('loading');
        try {
            await foremanApi.confirmAuth(sessionId);
            setStatus('success');
        } catch (err) {
            setStatus('error');
            setErrorMessage(
                err instanceof Error && err.message
                    ? err.message
                    : 'Помилка підтвердження. Можливо, час сесії минув.',
            );
        }
    };

    const handleDeny = async () => {
        if (!sessionId) return;

        setStatus('loading');
        try {
            // The token must be burnt server-side (F-9): a purely local "no"
            // left the refused link able to approve the login until its TTL.
            await foremanApi.denyAuth(sessionId);
            setStatus('denied');
        } catch (err) {
            setStatus('error');
            setErrorMessage(
                err instanceof Error && err.message
                    ? err.message
                    : 'Помилка. Можливо, час сесії вже минув.',
            );
        }
    };

    const borderTone = {
        prompt: 'border-accent',
        loading: 'border-accent',
        success: 'border-success',
        denied: 'border-danger',
        error: 'border-danger',
    }[status];

    return (
        <div className="flex min-h-screen w-full flex-col items-center justify-center bg-canvas p-5">
            <Card
                padding="lg"
                className={`w-full max-w-[420px] animate-rise border-2 text-center ${borderTone}`}
            >
                {status === 'prompt' && (
                    <>
                        <div
                            aria-hidden="true"
                            className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-full bg-surface-raised"
                        >
                            <ShieldQuestion size={40} className="text-accent-text" />
                        </div>
                        <h1 className="mb-4 text-3xl font-semibold text-ink">
                            Запит на вхід
                        </h1>
                        <p className="mb-8 text-lg leading-relaxed text-ink-muted">
                            Хтось намагається увійти в{' '}
                            <span className="font-semibold text-accent-text">панель бригадира</span> з
                            планшета на виробництві. Це ви?
                        </p>

                        <div className="flex flex-col gap-3">
                            <Button variant="success" size="lg" onClick={handleConfirm}>
                                Так, це я — дозволити
                            </Button>
                            <Button
                                variant="secondary"
                                size="lg"
                                className="text-danger"
                                onClick={handleDeny}
                            >
                                Ні, заблокувати
                            </Button>
                        </div>
                    </>
                )}

                {status === 'loading' && (
                    <div className="flex flex-col items-center gap-5 py-8">
                        <Spinner size="lg" label="Підтверджуємо вхід" />
                        <h2 className="text-2xl font-semibold text-accent-text">
                            Підтвердження…
                        </h2>
                    </div>
                )}

                {status === 'success' && (
                    <div aria-live="polite">
                        <div
                            aria-hidden="true"
                            className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-full bg-surface-raised"
                        >
                            <CheckCircle2 size={40} className="text-success" />
                        </div>
                        <h1 className="mb-4 text-3xl font-semibold text-success">
                            Успішно
                        </h1>
                        <p className="text-lg leading-relaxed text-ink-muted">
                            Вхід дозволено, планшет уже розблоковано.
                            <br />
                            <br />
                            <span className="font-semibold text-ink">Можете закрити цю сторінку.</span>
                        </p>
                    </div>
                )}

                {status === 'denied' && (
                    <div aria-live="assertive">
                        <div
                            aria-hidden="true"
                            className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-full bg-surface-raised"
                        >
                            <Ban size={40} className="text-danger" />
                        </div>
                        <h1 className="mb-4 text-3xl font-semibold text-danger">
                            Заблоковано
                        </h1>
                        <p className="text-lg leading-relaxed text-ink-muted">
                            Вхід відхилено, посилання більше не діє.
                            <br />
                            <br />
                            <span className="font-semibold text-ink">
                                Якщо це були не ви — змініть PIN-код.
                            </span>
                        </p>
                    </div>
                )}

                {status === 'error' && (
                    <div aria-live="assertive">
                        <div
                            aria-hidden="true"
                            className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-full bg-surface-raised"
                        >
                            <XCircle size={40} className="text-danger" />
                        </div>
                        <h1 className="mb-4 text-3xl font-semibold text-danger">
                            Відмовлено
                        </h1>
                        <p className="rounded-md border border-dashed border-danger bg-canvas p-4 text-lg leading-relaxed text-ink-muted">
                            {errorMessage}
                        </p>
                    </div>
                )}
            </Card>
        </div>
    );
}
