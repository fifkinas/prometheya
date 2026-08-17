import { ArrowLeft, Globe, Smartphone } from 'lucide-react';

import { useForemanLogin } from '@/TabletApp/components/useForemanLogin';
import { Button, Card, Input, Spinner } from '@/components/ui';

interface ForemanLoginProps {
    onLogin: (code: string) => void;
    onBack: () => void;
    /** The root page mounts this form as «Вхід для керівництва»; the tablet keeps the default. */
    title?: string;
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
export default function ForemanLogin({
    onLogin,
    onBack,
    title = 'Вхід для бригадира',
}: ForemanLoginProps) {
    const { state, actions } = useForemanLogin({ onLogin });

    const handleLocalBack = () => {
        if (state.showTgBinding) actions.hideTgBinding();
        else onBack();
    };

    const canSubmit = state.localCode.length > 0 && state.pinCode.length >= 4 && !state.isLoading;

    return (
        <div className="flex min-h-screen w-full items-center justify-center bg-canvas p-6">
            <div className="w-full max-w-[440px] animate-rise">
                {state.step === 'INPUT' && !state.showTgBinding && (
                    <Card padding="lg">
                        <h1 className="mb-6 text-center text-2xl font-semibold tracking-tight text-ink">
                            {title}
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
                                label="Пароль або PIN-код"
                                type="password"
                                inputSize="lg"
                                maxLength={72}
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
                                <ArrowLeft size={16} aria-hidden="true" />
                                Скасувати
                            </Button>
                        </form>
                    </Card>
                )}

                {state.step === 'INPUT' && state.showTgBinding && (
                    <Card padding="lg">
                        <h1 className="mb-2 text-center text-2xl font-semibold tracking-tight text-warning">
                            Увага
                        </h1>
                        {state.bindingReason === 'undeliverable' ? (
                            <p className="mb-6 text-center text-base leading-relaxed text-ink-muted">
                                Telegram не доставляє повідомлення від бота.
                                <br />
                                Схоже, чат видалено або прив’язка застаріла.
                                <br />
                                Відкрийте бота та прив’яжіть акаунт заново.
                            </p>
                        ) : (
                            <p className="mb-6 text-center text-base leading-relaxed text-ink-muted">
                                Ваш обліковий запис не прив’язано до Telegram.
                                <br />
                                Без цього вхід неможливий.
                            </p>
                        )}

                        <div className="mb-5 rounded-lg border border-line bg-surface-raised p-5">
                            <p className="mb-3 overline">Скопіюйте команду</p>
                            <code className="block rounded-md border border-line bg-canvas px-4 py-3 text-center font-mono text-lg text-accent-text select-all">
                                /start {state.localCode}
                            </code>
                        </div>

                        <div className="flex flex-col gap-3">
                            {/* Button visuals on an <a>: the primary `lg` recipe from
                                Button.tsx verbatim — a button nested in a link is
                                invalid, and a link that navigates must stay a link. */}
                            <a
                                href={`tg://resolve?domain=${BOT}&start=${state.localCode}`}
                                className="inline-flex items-center justify-center gap-2 font-semibold transition-[background-color,border-color,color,transform,opacity,box-shadow] duration-200 ease-swift cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed bg-accent text-on-accent hover:bg-accent-hover active:scale-[0.98] px-8 h-14 text-base rounded-lg w-full"
                            >
                                <Smartphone size={16} aria-hidden="true" />
                                Відкрити застосунок
                            </a>
                            <a
                                href={`https://telegram.me/${BOT}?start=${state.localCode}`}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex items-center justify-center gap-2 font-semibold transition-[background-color,border-color,color,transform,opacity,box-shadow] duration-200 ease-swift cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed bg-surface-hover text-ink border border-line hover:border-line-strong active:scale-[0.98] px-8 h-14 text-base rounded-lg w-full"
                            >
                                <Globe size={16} aria-hidden="true" />
                                Telegram Web
                            </a>
                            <Button variant="ghost" onClick={handleLocalBack}>
                                <ArrowLeft size={16} aria-hidden="true" />
                                Назад до вводу
                            </Button>
                        </div>
                    </Card>
                )}

                {state.step === 'WAITING' && (
                    <Card padding="lg">
                        <h1 className="mb-2 text-center text-2xl font-semibold tracking-tight text-ink">
                            Підтвердіть вхід
                        </h1>
                        <p className="mb-6 text-center text-base leading-relaxed text-ink-muted">
                            Пароль правильний.
                            <br />
                            Натисніть кнопку в Telegram, щоб завершити вхід.
                        </p>

                        <div className="mb-6 flex flex-col items-center gap-4 rounded-lg border border-line bg-surface-raised px-5 py-8">
                            <Spinner size="lg" label="Очікуємо підтвердження" />
                            <p className="text-lg font-semibold text-accent-text">Очікування…</p>
                        </div>

                        <p className="mb-3 text-center text-sm text-ink-subtle">
                            Бот не надіслав повідомлення або ви видалили чат?
                        </p>
                        <a
                            href={`https://t.me/${BOT}`}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="mb-4 w-full inline-flex items-center justify-center gap-2 font-semibold transition-[background-color,border-color,color,transform,opacity,box-shadow] duration-200 ease-swift cursor-pointer bg-transparent text-ink-muted border border-line hover:border-line-strong hover:text-ink active:scale-[0.98] px-6 h-11 text-sm rounded-md"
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
