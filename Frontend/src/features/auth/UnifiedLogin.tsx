import { useState } from 'react';
import type { ReactNode, SyntheticEvent } from 'react';
import { ArrowLeft, House, KeyRound, QrCode, Send } from 'lucide-react';

import { authApi } from '@/api/authService';
import type { IdentifyResult } from '@/api/authService';
import ForemanLogin from '@/TabletApp/components/ForemanLogin';
import { TELEGRAM_BOT_URL } from '@/features/auth/telegram';
import { HomeLoginDoor } from '@/features/auth/HomeLoginDoor';
import { HELP_LINK, OFFICE_WITHOUT_PASSWORD } from '@/features/auth/signInWords';
import { MIN_PASSWORD_LENGTH, PASSWORD_TOO_SHORT } from '@/features/profile/passwordRules';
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

type Step = 'CONTACT' | 'PASSWORD' | 'TELEGRAM' | 'PROMOTED' | 'TELEGRAM_BIND' | 'HOME';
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
    /**
     * The server's refusal of the scanned code, in its own words («СК-23»):
     * said over the form, where the next step is decided.
     */
    notice?: string | null;
    /**
     * What this browser just did to itself, on its way out here («СК-40»): the
     * reason the person is looking at a login form. Not a refusal, so not in the
     * refusal's colours.
     */
    leaveNotice?: string | null;
    /**
     * The server's sentence about a home session that just ended («СК-45»): on
     * day 90 the A1 sentence, otherwise «Вхід з дому закінчився…». Said on the
     * first screen and again on the door's form.
     */
    homeNotice?: string | null;
    /**
     * The worker's door found nobody with this number («СК-55», E4). Said
     * under the field and kept there until the number changes.
     */
    numberRefusal?: string | null;
    /** The person edited the number: the line about the old one is cleared. */
    onNumberEdit?: () => void;
}

/**
 * «Не входить - що робити?» («СК-55», E9): `/help` needs no sign-in. A new
 * tab, so the wait behind it (the new phone's poll) is not left.
 */
export function HelpLink() {
    return (
        <a
            href="/help"
            target="_blank"
            rel="noopener noreferrer"
            className="mt-4 block text-center text-base font-semibold text-accent-text underline underline-offset-4"
        >
            {HELP_LINK}
        </a>
    );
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
    notice = null,
    leaveNotice = null,
    homeNotice = null,
    numberRefusal = null,
    onNumberEdit,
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
        onNumberEdit?.();
    };

    const editContact = (next: string) => {
        if (next !== contact) onNumberEdit?.();
        setContact(next);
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
                // «СК-54» (P-187.4): one road for every password account, so
                // `promoted` comes with a ticket and the first-password form.
                // Without one (an older server) it lands on the uniform screen,
                // which names the keeper's step: D25 was the CONTACT form
                // drawn back with no word, because PROMOTED needs a ticket. A
                // promoted number never goes through the worker door any more.
                setStep(result.login_ticket ? 'PROMOTED' : 'TELEGRAM');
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

    if (step === 'PROMOTED' && answer?.login_ticket) {
        return (
            <FirstPasswordScreen
                ticket={answer.login_ticket}
                roleLabel={answer.role_label}
                wasReset={answer.password_reset}
                onDone={() => setStep('TELEGRAM_BIND')}
                onBack={backToContact}
            />
        );
    }

    if (step === 'TELEGRAM_BIND') {
        // Half the login is done: the password exists. What is left is the
        // second factor, and until it is bound `get_current_user` refuses the
        // account — so this screen is a step in a sequence, not the dead end
        // the QR-code screen below is for somebody with no code.
        //
        // A plain bot link, never a `lnk_` deep link. Until 04.09.2026 the
        // answer to the password carried a binding ticket and this screen
        // spent it, which meant whoever set the password bound the chat in the
        // same breath — including, if the phone number was not theirs, a
        // stranger. The bot asks for the payroll number instead, and the copy
        // below has to say so: a link that leads to an unannounced question is
        // how somebody decides the system is broken and stops.
        return (
            <Screen>
                <Card padding="lg">
                    <h1 className="mb-4 text-center text-2xl font-semibold tracking-tight text-ink">
                        Пароль збережено
                    </h1>
                    <p className="mb-6 text-center text-base leading-relaxed text-ink-muted">
                        Залишився останній крок: підтвердіть себе в Telegram-боті. Він запитає ваш
                        табельний номер і новий пароль. Без цього вхід не завершиться - так система
                        переконується, що це справді ви.
                    </p>
                    <div className="flex flex-col gap-3">
                        <a
                            href={TELEGRAM_BOT_URL}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex h-14 w-full items-center justify-center gap-2 rounded-lg border border-line bg-surface-hover px-8 text-base font-semibold text-ink transition-[background-color,border-color,color,transform] duration-200 ease-swift hover:border-line-strong active:scale-[0.98]"
                        >
                            <Send size={16} aria-hidden="true" />
                            Відкрити Telegram-бота
                        </a>
                        <Button variant="ghost" onClick={backToContact}>
                            <ArrowLeft size={16} aria-hidden="true" />
                            Увійти з новим паролем
                        </Button>
                    </div>
                </Card>
            </Screen>
        );
    }

    if (step === 'HOME') {
        return (
            <Screen>
                <HomeLoginDoor
                    contact={contact.replace(/\s+/g, '')}
                    onBack={() => setStep('TELEGRAM')}
                    notice={homeNotice}
                />
            </Screen>
        );
    }

    if (step === 'TELEGRAM') {
        // The screen a worker and a stranger both land on, and it says the same
        // thing to both. It has no bot link since «СК-32»: a worker connects
        // Telegram in «Мій профіль», on a session the plant saw today.
        return (
            <Screen>
                <Card padding="lg">
                    <div className="mb-4 flex justify-center text-ink-muted">
                        <QrCode size={40} aria-hidden="true" />
                    </div>
                    <h1 className="mb-4 text-center text-2xl font-semibold tracking-tight text-ink">
                        Потрібен код з екрана столу
                    </h1>
                    {notice && (
                        <p
                            role="alert"
                            className="mb-4 rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                        >
                            {notice}
                        </p>
                    )}
                    <p className="mb-4 text-center text-base leading-relaxed text-ink-muted">
                        Підійдіть до свого столу й наведіть камеру телефона на код з екрана столу -
                        ви увійдете в систему і сядете за цей стіл.
                    </p>
                    {/* «СК-54» (P-187.4, D1, D22): the same paragraph for every
                        number, known or not, so it discloses nothing. It gives
                        an office person without a password the keeper's step,
                        and says whom the door from home below is for. */}
                    <p
                        className="mb-6 text-center text-sm leading-relaxed text-ink-muted"
                        data-testid="office-without-password"
                    >
                        {OFFICE_WITHOUT_PASSWORD}
                    </p>
                    {/* «СК-45», D6: only while the plant's switch is on. The
                        flag is about the plant, not the person, so a stranger
                        sees the same link a worker does. */}
                    {answer?.home_login === true && (
                        <Button
                            variant="secondary"
                            className="mb-3 w-full"
                            onClick={() => setStep('HOME')}
                        >
                            <House size={16} aria-hidden="true" />
                            Увійти з дому за паролем
                        </Button>
                    )}
                    <Button variant="ghost" className="w-full" onClick={backToContact}>
                        <ArrowLeft size={16} aria-hidden="true" />
                        Назад
                    </Button>
                    <p className="mt-6 text-center text-sm text-ink-subtle">
                        Якщо вас ще немає в системі - бригадир додасть вас і видасть табельний
                        номер.
                    </p>
                    <HelpLink />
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
                    Введіть свій {kind === 'phone' ? 'номер телефону' : 'email'} - далі система
                    підкаже, що робити.
                </p>

                {leaveNotice && (
                    <p
                        role="status"
                        className="mb-5 rounded-md border border-line bg-surface-raised p-3 text-sm font-semibold text-ink"
                    >
                        {leaveNotice}
                    </p>
                )}

                {homeNotice && (
                    <p
                        role="status"
                        className="mb-5 rounded-md border border-line bg-surface-raised p-3 text-sm font-semibold text-ink"
                    >
                        {homeNotice}
                    </p>
                )}

                {notice && (
                    <p
                        role="alert"
                        className="mb-5 rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                    >
                        {notice}
                    </p>
                )}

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
                            onChange={(e) => editContact(formatPhoneNumber(e.target.value))}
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
                            onChange={(e) => editContact(e.target.value)}
                        />
                    )}

                    {numberRefusal && (
                        <p
                            role="alert"
                            className="-mt-2 rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                        >
                            {numberRefusal}
                        </p>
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

export function Screen({ children }: { children: ReactNode }) {
    return (
        <div className="flex min-h-screen w-full items-center justify-center bg-canvas p-6">
            <div className="w-full max-w-[440px] animate-rise">{children}</div>
        </div>
    );
}

interface FirstPasswordScreenProps {
    /** Stands in for the payroll number — /auth/identify already knows who this is. */
    ticket: string;
    /** «Вас підвищено до …», when the server named the new post. */
    roleLabel: string | null;
    /** Whether the password is missing because somebody reset it, not because it never existed. */
    wasReset: boolean;
    /** Password stored. Nothing comes back with it — see `authApi.setFirstPassword`. */
    onDone: () => void;
    onBack: () => void;
}

/**
 * The screen that replaced the temporary password.
 *
 * Until 28.08.2026 a promotion ended here with a plaque: wait for a director,
 * he will read you a six-digit code. The owner's word for it was «бред» — the
 * code travelled by voice across a shop floor, lived in a chat, and existed
 * only so the person could immediately replace it. So the person types the
 * password they want, here, the first time they come to the door.
 *
 * No cookie comes back from this, and since 04.09.2026 no binding link either.
 * The account is still short a second factor, and `get_current_user` refuses
 * one without a bound Telegram chat — so TELEGRAM_BIND is the next step rather
 * than the dashboard, and it points at the bot's front door, where the person
 * is asked for the payroll number only the account's owner knows.
 *
 * Every password account reaches this form since «СК-54» (P-187.4), and since
 * «СК-32» it asks for the six digits the keeper read out when they opened the
 * hour: a phone number alone is what anybody who knows the person has.
 */
function FirstPasswordScreen({
    ticket,
    roleLabel,
    wasReset,
    onDone,
    onBack,
}: FirstPasswordScreenProps) {
    const [code, setCode] = useState('');
    const [password, setPassword] = useState('');
    const [repeat, setRepeat] = useState('');
    const [error, setError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);

    const submit = async (e: SyntheticEvent) => {
        e.preventDefault();
        // The dossier shows it as «123 456», and that is how it gets typed.
        const digits = code.replaceAll(' ', '');
        if (!digits) {
            setError('Введіть код від керівника: його читає керівник зміни або директор');
            return;
        }
        if (password.length < MIN_PASSWORD_LENGTH) {
            setError(PASSWORD_TOO_SHORT);
            return;
        }
        if (password !== repeat) {
            setError('Паролі не збігаються');
            return;
        }
        setError(null);
        setSaving(true);
        try {
            await authApi.setFirstPassword({ ticket, password, code: digits });
            onDone();
        } catch (err) {
            setError(err instanceof Error ? err.message : 'Сервер не відповідає');
        } finally {
            setSaving(false);
        }
    };

    return (
        <Screen>
            <Card padding="lg">
                <h1 className="mb-4 text-center text-2xl font-semibold tracking-tight text-ink">
                    {wasReset ? 'Пароль скинуто' : 'Вас підвищено'}
                </h1>
                <p className="mb-6 text-center text-base leading-relaxed text-ink-muted">
                    {wasReset ? (
                        <>
                            Керівництво скинуло ваш пароль. Придумайте новий - далі ви входитимете з
                            ним.
                        </>
                    ) : (
                        <>
                            Тепер ваша роль - {roleLabel ?? 'керівна'}. Такий обліковий запис
                            входить за паролем, а не за QR-кодом. Придумайте пароль - його не знає
                            ніхто, крім вас.
                        </>
                    )}
                </p>

                <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-5">
                    <Input
                        label="Код від керівника"
                        inputMode="numeric"
                        autoComplete="one-time-code"
                        inputSize="lg"
                        maxLength={7}
                        autoFocus
                        required
                        disabled={saving}
                        hint="Шість цифр. Їх читає керівник зміни або директор, коли відкриває вам вікно для пароля."
                        value={code}
                        onChange={(e) => setCode(e.target.value)}
                    />
                    <Input
                        label="Новий пароль"
                        type="password"
                        inputSize="lg"
                        maxLength={72}
                        required
                        disabled={saving}
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                    />
                    <Input
                        label="Повторіть пароль"
                        type="password"
                        inputSize="lg"
                        maxLength={72}
                        required
                        disabled={saving}
                        value={repeat}
                        onChange={(e) => setRepeat(e.target.value)}
                        error={error ?? undefined}
                    />
                    <Button type="submit" size="xl" isLoading={saving}>
                        Зберегти пароль
                    </Button>
                    <Button type="button" variant="ghost" onClick={onBack} disabled={saving}>
                        <ArrowLeft size={16} aria-hidden="true" />
                        Назад
                    </Button>
                </form>

                <p className="mt-6 text-center text-sm text-ink-subtle">
                    Далі знадобиться підтвердження в Telegram - бот запитає ваш табельний номер. Без
                    цього вхід не завершиться.
                </p>
            </Card>
        </Screen>
    );
}
