import { useForemanLogin } from '@/TabletApp/components/useForemanLogin';
import { Button, Card, Input, Spinner } from '@/components/ui';

interface ForemanLoginProps {
    onLogin: (code: string) => void;
    onBack: () => void;
}

const BOT = 'prometeya_auth_Bot';

/**
 * Foreman sign-in on the wall tablet.
 *
 * Rebuilt for Phase 5. Three things were wrong beyond the styling:
 *   - roughly fifteen of its classes (loader-container, industrial-box,
 *     tg-help-text, auth-wait-card, pin-input…) existed in no stylesheet;
 *   - every visible string was Russian, on a Ukrainian shop floor;
 *   - there was no <form>, so Enter did nothing and the tablet keyboard
 *     offered no submit key — on a touch kiosk that matters.
 *
 * Also gone: mt-15 / max-w-350. Tailwind v4 multiplies the dynamic scale by
 * 0.25rem, so those were 3.75rem and 87.5rem — several times the intent.
 */
export default function ForemanLogin({ onLogin, onBack }: ForemanLoginProps) {
    const { state, actions } = useForemanLogin({ onLogin });

    const handleLocalBack = () => {
        if (state.showTgBinding) actions.hideTgBinding();
        else onBack();
    };

    const canSubmit = state.localCode.length > 0 && state.pinCode.length >= 4 && !state.isLoading;

    return (
        <div className="flex min-h-screen w-full items-center justify-center bg-canvas p-6">
            <div className="w-full max-w-[440px] animate-fade-in-up">
                {state.step === 'INPUT' && !state.showTgBinding && (
                    <Card padding="lg">
                        <h1 className="mb-6 text-center text-2xl font-black uppercase tracking-tight text-ink">
                            Вхід для бригадира
                        </h1>

                        <form
                            onSubmit={(e) => {
                                e.preventDefault();
                                if (canSubmit) void actions.requestAuth();
                            }}
                            className="flex flex-col gap-5"
                        >
                            <Input
                                label="Табельний номер"
                                type="tel"
                                inputMode="numeric"
                                inputSize="lg"
                                className="text-center tracking-[0.3em]"
                                value={state.localCode}
                                onChange={(e) => actions.handleCodeInput(e.target.value)}
                                disabled={state.isLoading}
                                autoFocus
                            />

                            <Input
                                label="PIN-код (4 цифри)"
                                type="password"
                                inputMode="numeric"
                                inputSize="lg"
                                maxLength={4}
                                className="text-center tracking-[0.5em]"
                                value={state.pinCode}
                                onChange={(e) => actions.handlePinInput(e.target.value)}
                                disabled={state.isLoading}
                                error={state.errorMsg || undefined}
                            />

                            <Button
                                type="submit"
                                size="xl"
                                disabled={!canSubmit}
                                isLoading={state.isLoading}
                            >
                                Увійти
                            </Button>
                            <Button
                                type="button"
                                variant="ghost"
                                onClick={handleLocalBack}
                                disabled={state.isLoading}
                            >
                                ← Скасувати
                            </Button>
                        </form>
                    </Card>
                )}

                {state.step === 'INPUT' && state.showTgBinding && (
                    <Card padding="lg">
                        <h1 className="mb-2 text-center text-2xl font-black uppercase tracking-tight text-warning">
                            Увага
                        </h1>
                        <p className="mb-6 text-center text-base leading-relaxed text-ink-muted">
                            Ваш обліковий запис не прив’язано до Telegram.
                            <br />
                            Без цього вхід неможливий.
                        </p>

                        <div className="mb-5 rounded-2xl border border-line bg-surface-raised p-5">
                            <p className="mb-3 text-xs font-black uppercase tracking-wider text-ink-muted">
                                Скопіюйте команду
                            </p>
                            <code className="block rounded-xl border border-line bg-canvas px-4 py-3 text-center font-mono text-lg text-accent-text select-all">
                                /start {state.localCode}
                            </code>
                        </div>

                        <div className="flex flex-col gap-3">
                            <a
                                href={`tg://resolve?domain=${BOT}&start=${state.localCode}`}
                                className="inline-flex h-14 w-full items-center justify-center rounded-[20px] bg-accent text-lg font-black uppercase tracking-wider text-on-accent transition-colors hover:bg-accent-hover"
                            >
                                📱 Відкрити застосунок
                            </a>
                            <a
                                href={`https://telegram.me/${BOT}?start=${state.localCode}`}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex h-14 w-full items-center justify-center rounded-[20px] border border-line bg-surface-hover text-lg font-black uppercase tracking-wider text-ink transition-colors hover:border-line-strong"
                            >
                                🌐 Telegram Web
                            </a>
                            <Button variant="ghost" onClick={handleLocalBack}>
                                ← Назад до вводу
                            </Button>
                        </div>
                    </Card>
                )}

                {state.step === 'WAITING' && (
                    <Card padding="lg">
                        <h1 className="mb-2 text-center text-2xl font-black uppercase tracking-tight text-ink">
                            Підтвердіть вхід
                        </h1>
                        <p className="mb-6 text-center text-base leading-relaxed text-ink-muted">
                            PIN-код правильний.
                            <br />
                            Натисніть кнопку в Telegram, щоб завершити вхід.
                        </p>

                        <div className="mb-6 flex flex-col items-center gap-4 rounded-2xl border border-line bg-surface-raised px-5 py-8">
                            <Spinner size="lg" label="Очікуємо підтвердження" />
                            <p className="text-lg font-black uppercase tracking-widest text-accent-text">
                                Очікування…
                            </p>
                        </div>

                        <p className="mb-3 text-center text-sm text-ink-subtle">
                            Бот не надіслав повідомлення або ви видалили чат?
                        </p>
                        <a
                            href={`https://t.me/${BOT}`}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="mb-4 inline-flex w-full items-center justify-center gap-2 rounded-2xl border border-line px-5 py-3 text-sm font-bold text-info transition-colors hover:border-info"
                        >
                            <svg
                                width="20"
                                height="20"
                                viewBox="0 0 24 24"
                                fill="currentColor"
                                aria-hidden="true"
                            >
                                <path d="M12 0C5.373 0 0 5.373 0 12s5.373 12 12 12 12-5.373 12-12S18.627 0 12 0zm5.894 8.221l-1.97 9.28c-.145.658-.537.818-1.084.508l-3-2.21-1.446 1.394c-.14.18-.357.295-.6.295-.002 0-.003 0-.005 0l.213-3.054 5.56-5.022c.24-.213-.054-.334-.373-.121l-6.869 4.326-2.96-.924c-.64-.203-.658-.64.135-.954l11.566-4.458c.538-.196 1.006.128.832.94z" />
                            </svg>
                            Відкрити Telegram-бота
                        </a>

                        <Button variant="ghost" onClick={actions.resetToInput}>
                            Скасувати
                        </Button>
                    </Card>
                )}
            </div>
        </div>
    );
}
