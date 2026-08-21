import { useState } from 'react';
import type { ReactNode, SyntheticEvent } from 'react';
import { ArrowLeft, KeyRound, QrCode, Send } from 'lucide-react';

import { authApi } from '@/api/authService';
import type { IdentifyResult } from '@/api/authService';
import ForemanLogin from '@/TabletApp/components/ForemanLogin';
import { TELEGRAM_BOT_URL, botStartLink } from '@/features/auth/telegram';
import { Button, Card, Input, useToast } from '@/components/ui';

/**
 * One door instead of three.
 *
 * The plant used to ask the person to know which of them they were before they
 * had said anything: a QR code for a worker, a «Вхід для керівництва» button
 * for management, and a plaque telling everybody else to go and find a
 * foreman. Somebody promoted overnight met all three and could act on none —
 * the QR door refused them, the other button was not obviously theirs, and the
 * plaque was for new hires. The owner, 21.08.2026: one field, and the system
 * works out the rest.
 *
 * So: a phone number or an email, and `/auth/identify` decides. That route is
 * careful about what it says back — a worker and a stranger get the same
 * answer word for word, because otherwise this form becomes a way to ask
 * whether somebody works here. The screens below inherit that: the TELEGRAM
 * step is what both of them see.
 */

type Step = 'CONTACT' | 'PASSWORD' | 'TELEGRAM' | 'PROMOTED';
type ContactKind = 'phone' | 'email';

interface UnifiedLoginProps {
    /** Whether this browser holds a QR code the server might still honour. */
    hasQrSession: boolean;
    /** The scanned code itself, passed to /auth/identify. */
    sessionId: string | null;
    /** The existing QR door — used unchanged when there is a code to spend. */
    onWorkerLogin: (contact: string) => void;
    /** A password login finished: the cookie is set, go and read who it is. */
    onManagementLogin: () => void;
    isSubmitting: boolean;
}

function formatPhoneNumber(value: string) {
    let val = value.replace(/[^\d+]/g, '');
    if (!val.startsWith('+380')) {
        if (val.startsWith('0')) val = '+38' + val;
        else if (val.startsWith('380')) val = '+' + val;
        else val = '+380';
    }
    return val.slice(0, 13);
}

export function UnifiedLogin({
    hasQrSession,
    sessionId,
    onWorkerLogin,
    onManagementLogin,
    isSubmitting,
}: UnifiedLoginProps) {
    const toast = useToast();
    const [step, setStep] = useState<Step>('CONTACT');
    const [kind, setKind] = useState<ContactKind>('phone');
    const [contact, setContact] = useState('+380');
    const [identifying, setIdentifying] = useState(false);
    const [answer, setAnswer] = useState<IdentifyResult | null>(null);

    const backToContact = () => {
        setStep('CONTACT');
        setAnswer(null);
    };

    const changeKind = (next: ContactKind) => {
        setKind(next);
        setContact(next === 'phone' ? '+380' : '');
    };

    const submitContact = async (e: SyntheticEvent) => {
        e.preventDefault();
        const value = contact.replace(/\s+/g, '');
        setIdentifying(true);
        try {
            const result = await authApi.identify({ contact: value, session_id: sessionId });
            setAnswer(result);

            if (result.outcome === 'management') {
                setStep('PASSWORD');
                return;
            }
            if (result.outcome === 'promoted') {
                setStep('PROMOTED');
                return;
            }
            // A worker holding a live code goes through the door they always
            // went through, with every check it has always made — the LAN
            // rule, the code itself, the tablet unlock. Nothing here is a
            // shortcut past it; this screen only stopped them typing into the
            // wrong form first.
            if (hasQrSession) {
                onWorkerLogin(value);
                return;
            }
            setStep('TELEGRAM');
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Сервер не відповідає', 6000);
        } finally {
            setIdentifying(false);
        }
    };

    if (step === 'PASSWORD' && answer?.login_ticket) {
        return (
            <ForemanLogin
                title="Введіть пароль"
                ticket={answer.login_ticket}
                telegramTicket={answer.telegram_ticket ?? undefined}
                onLogin={onManagementLogin}
                onBack={backToContact}
            />
        );
    }

    if (step === 'PROMOTED') {
        return (
            <Screen>
                <Card padding="lg">
                    <h1 className="mb-4 text-center text-2xl font-semibold tracking-tight text-ink">
                        Вас підвищено
                    </h1>
                    <p className="mb-6 text-center text-base leading-relaxed text-ink-muted">
                        Тепер ваша роль — {answer?.role_label ?? 'керівна'}. Такий обліковий запис
                        входить за паролем, а не за QR-кодом.
                    </p>
                    <div className="mb-6 rounded-lg border border-line bg-surface-raised p-5 text-sm leading-relaxed text-ink-muted">
                        <ol className="list-decimal space-y-2 pl-5">
                            <li>Керівник видасть вам тимчасовий пароль.</li>
                            <li>Поверніться сюди і введіть свій номер та цей пароль.</li>
                            <li>Придумаєте власний пароль — тимчасовий діє до першого входу.</li>
                            <li>Підтвердите вхід у Telegram-боті.</li>
                        </ol>
                    </div>
                    <Button variant="ghost" onClick={backToContact}>
                        <ArrowLeft size={16} aria-hidden="true" />
                        Назад
                    </Button>
                </Card>
            </Screen>
        );
    }

    if (step === 'TELEGRAM') {
        // The screen a worker and a stranger both land on, and it says the same
        // thing to both. The bot link carries a ticket only when the server
        // issued one — which it does for somebody standing at a tablet with a
        // scanned code, and for nobody else.
        const href = answer?.telegram_ticket
            ? botStartLink(`lnk_${answer.telegram_ticket}`)
            : TELEGRAM_BOT_URL;
        return (
            <Screen>
                <Card padding="lg">
                    <div className="mb-4 flex justify-center text-ink-muted">
                        <QrCode size={40} aria-hidden="true" />
                    </div>
                    <h1 className="mb-4 text-center text-2xl font-semibold tracking-tight text-ink">
                        Потрібен QR-код
                    </h1>
                    <p className="mb-6 text-center text-base leading-relaxed text-ink-muted">
                        Підійдіть до планшета в цеху й наведіть камеру на QR-код — після цього ви
                        увійдете в систему.
                    </p>
                    <div className="flex flex-col gap-3">
                        <a
                            href={href}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex h-14 w-full items-center justify-center gap-2 rounded-lg border border-line bg-surface-hover px-8 text-base font-semibold text-ink transition-[background-color,border-color,color,transform] duration-200 ease-swift hover:border-line-strong active:scale-[0.98]"
                        >
                            <Send size={16} aria-hidden="true" />
                            Відкрити Telegram-бота
                        </a>
                        <Button variant="ghost" onClick={backToContact}>
                            <ArrowLeft size={16} aria-hidden="true" />
                            Назад
                        </Button>
                    </div>
                    <p className="mt-6 text-center text-sm text-ink-subtle">
                        Якщо вас ще немає в системі — бригадир додасть вас і видасть табельний
                        номер.
                    </p>
                </Card>
            </Screen>
        );
    }

    const busy = identifying || isSubmitting;

    return (
        <Screen>
            <Card padding="lg">
                <div className="mb-4 flex justify-center text-ink-muted">
                    <KeyRound size={32} aria-hidden="true" />
                </div>
                <h1 className="mb-2 text-center text-2xl font-semibold tracking-tight text-ink">
                    Вхід у систему
                </h1>
                <p className="mb-6 text-center text-sm leading-relaxed text-ink-subtle">
                    Введіть свій {kind === 'phone' ? 'номер телефону' : 'email'} — далі система
                    підкаже, що робити.
                </p>

                <form onSubmit={(e) => void submitContact(e)} className="flex flex-col gap-5">
                    {kind === 'phone' ? (
                        <Input
                            label="Номер телефону"
                            type="tel"
                            inputMode="tel"
                            inputSize="lg"
                            required
                            disabled={busy}
                            value={contact}
                            onChange={(e) => setContact(formatPhoneNumber(e.target.value))}
                        />
                    ) : (
                        <Input
                            label="Електронна пошта"
                            type="email"
                            inputSize="lg"
                            placeholder="mail@example.com"
                            required
                            disabled={busy}
                            value={contact}
                            onChange={(e) => setContact(e.target.value)}
                        />
                    )}

                    <Button type="submit" size="xl" isLoading={busy}>
                        Далі
                    </Button>
                </form>

                <div className="mt-6 flex justify-center">
                    <Button
                        variant="ghost"
                        onClick={() => changeKind(kind === 'phone' ? 'email' : 'phone')}
                        className="text-sm"
                        disabled={busy}
                    >
                        {kind === 'phone' ? 'Увійти за допомогою email' : 'Повернутися до телефону'}
                    </Button>
                </div>
            </Card>
        </Screen>
    );
}

function Screen({ children }: { children: ReactNode }) {
    return (
        <div className="flex min-h-screen w-full items-center justify-center bg-canvas p-6">
            <div className="w-full max-w-[440px] animate-rise">{children}</div>
        </div>
    );
}
