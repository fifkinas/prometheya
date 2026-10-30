import { useEffect, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import {
    accessesApi,
    type GoogleAccount,
    type MailboxRotation,
    type OffboardingChecklist,
    type OffboardingStep,
    type RotationResult,
    type StepResult,
} from '@/api/accesses.api';
import { accessKeys } from '@/api/queryKeys';
import { Badge, Button, Input, Modal, useToast } from '@/components/ui';
import { day, stamp } from '@/features/staff/offboardingDates';

/**
 * A leaver's checklist («И-5b», decision 6), drawn the same on the registry's card
 * «Доступи та офбординг» and on the person's own card.
 *
 * The in-site steps arrive already done — the archive did them — so the reader
 * sees proof, not chores. An open step names who closes it and by when; the two
 * buttons are drawn only where the server said `can_act` (the assignee, or a
 * holder of `manage_accesses`), never as buttons that would answer 403.
 *
 * «Виконано» asks nothing: the server refuses a second press, and the row it
 * closes is the visible result. «Пропустити — чому?» opens a reason in place,
 * not a dialog, because the reason is the one field and the step stays in view.
 *
 * «И-5c»: where the server offers `auto` (the Workspace key is in place and the
 * reader holds MANAGE_ACCESSES), a third button lets Google close a shared
 * mailbox's step with a new password. It cannot be taken back from here, so it
 * opens a dialog that says what will happen. The new password is shown in that
 * dialog once: it lives in this component's state only, the dialog cannot be
 * dismissed by a stray click
 * while it is on screen, and the checklists are re-read only after it closes —
 * the registry's card lists open checklists only, and re-reading earlier would
 * unmount the row together with the one copy of the password.
 *
 * «И-5c-fix»: the leaver's own Google account is a hand step. Its row says the
 * address, who last changed it on the person's card and when — the person
 * edits it in «Мій профіль», so that line is what the director checks before
 * suspending anything — and links to the admin console's search for it. The
 * director suspends the account there and presses «Виконано» like any manual
 * step; no button here acts on it.
 *
 * «И-5f» (decision «В-45» ★ a): a shared mailbox's step is the hand rotation, in
 * the row and in order — «Згенерувати пароль» (20 characters from the server,
 * shown once with «Копіювати пароль», gone after 60 s or when the row leaves
 * the screen), the mailbox in the admin console, the same password into the
 * vault item, then «Пароль змінено», which is «Виконано» under its real name.
 * The password lives in this row's state only: no query cache, no storage.
 */

/** How long a generated password stays on screen («И-5f»). */
export const PASSWORD_SHOWN_MS = 60_000;

/** The hand rotation of a shared mailbox, drawn under its open step («И-5f»). */
function MailboxSteps({ step, mailbox }: { step: OffboardingStep; mailbox: MailboxRotation }) {
    const [password, setPassword] = useState<string | null>(null);
    const [copied, setCopied] = useState<Copied>('idle');
    const [shownOnce, setShownOnce] = useState(false);
    const generate = useMutation({
        mutationFn: () => accessesApi.mailboxPassword(step.id),
        onSuccess: (value) => {
            setPassword(value);
            setCopied('idle');
            setShownOnce(true);
        },
    });

    useEffect(() => {
        if (password === null) return undefined;
        const timer = window.setTimeout(() => setPassword(null), PASSWORD_SHOWN_MS);
        return () => window.clearTimeout(timer);
    }, [password]);

    const copy = async () => {
        if (!password) return;
        try {
            await navigator.clipboard.writeText(password);
            setCopied('copied');
        } catch {
            setCopied('failed');
        }
    };

    const where = mailbox.address ?? 'скриньку';
    return (
        <ol className="m-0 mt-2 flex list-decimal flex-col gap-2 pl-5 text-sm text-ink">
            <li>
                <div className="flex flex-wrap items-center gap-2">
                    <Button
                        size="sm"
                        variant="secondary"
                        isLoading={generate.isPending}
                        onClick={() => generate.mutate()}
                    >
                        {shownOnce ? 'Згенерувати новий пароль' : 'Згенерувати пароль'}
                    </Button>
                    {password !== null && (
                        <>
                            <output
                                aria-label="Новий пароль"
                                className="rounded-lg border border-line bg-surface-raised px-3 py-1 font-mono text-base text-ink select-all break-all"
                            >
                                {password}
                            </output>
                            <Button size="sm" variant="secondary" onClick={() => void copy()}>
                                {copied === 'copied' ? 'Скопійовано' : 'Копіювати пароль'}
                            </Button>
                        </>
                    )}
                </div>
                <p className="m-0 mt-1 text-xs text-ink-muted">
                    {password !== null
                        ? 'Показано один раз: через 60 с пароль зникне, і сайт його більше не покаже'
                        : shownOnce
                          ? 'Пароль сховано. Якщо ще не вставили його в Google — згенеруйте новий'
                          : '20 знаків. Сайт пароль не зберігає'}
                </p>
                {copied === 'failed' && (
                    <p role="alert" className="m-0 text-sm text-danger">
                        Браузер не дав скопіювати — виділіть пароль і скопіюйте вручну
                    </p>
                )}
                <ErrorText error={generate.error} />
            </li>
            <li>
                <a
                    href={mailbox.console_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-accent-text underline"
                >
                    {mailbox.address
                        ? `Відкрити ${mailbox.address} у консолі Google`
                        : 'Відкрити список акаунтів у консолі Google'}
                </a>{' '}
                — відкрийте {where}, «Скинути пароль», вставте новий
            </li>
            <li>
                Збережіть той самий пароль у сховищі паролів
                {mailbox.vault_item_hint ? `: запис «${mailbox.vault_item_hint}»` : ''}
            </li>
            <li>Натисніть «Пароль змінено» — сайт запише, коли і хто змінив</li>
        </ol>
    );
}

/** The hand step's three facts, drawn under an open «Призупинити акаунт Google» step. */
function GoogleAccountFacts({ account }: { account: GoogleAccount }) {
    return (
        <div className="mt-1 flex flex-col gap-0.5 text-xs text-ink-muted">
            <p className="m-0">
                Адреса: <span className="break-all text-ink">{account.address}</span>
            </p>
            <p className="m-0 tabular-nums">
                {account.changed_by
                    ? `Адресу в картці востаннє змінив(ла) ${account.changed_by} ${stamp(account.changed_at)}`
                    : 'Змін цієї адреси в журналі немає'}
            </p>
            <p className="m-0">
                <a
                    href={account.console_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-accent-text underline"
                >
                    Знайти акаунт у консолі Google
                </a>{' '}
                — відкрийте його, натисніть «Призупинити», потім тут «Виконано»
            </p>
        </div>
    );
}

function stepLine(step: OffboardingStep): string {
    if (step.status === 'open') {
        return `відповідає ${step.assignee.full_name} · до ${stamp(step.due_at)}`;
    }
    // A step nobody pressed was closed by the morning sync (the Hik door).
    const by = step.done_by ? step.done_by.full_name : 'звірка Hik-Connect';
    if (step.status === 'skipped') {
        return `пропущено ${stamp(step.done_at)} · ${by}: ${step.note ?? ''}`;
    }
    return `виконано ${stamp(step.done_at)} · ${by}`;
}

interface AutoTarget {
    step: OffboardingStep;
    person: string;
}

function StepRow({
    step,
    person,
    onAuto,
}: {
    step: OffboardingStep;
    person: string;
    onAuto: (target: AutoTarget) => void;
}) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [skipping, setSkipping] = useState(false);
    const [note, setNote] = useState('');

    const settled = (answer: StepResult) => {
        void queryClient.invalidateQueries({ queryKey: accessKeys.all });
        if (answer.checklist_closed) {
            toast.info(`Список офбордингу «${person}» закрито: відкритих кроків не лишилося`);
        }
    };

    const done = useMutation({
        mutationFn: () => accessesApi.completeStep(step.id),
        onSuccess: settled,
        onError: (error: Error) =>
            toast.error(error.message || `Не вдалося відмітити «${step.title}»`, 6000),
    });

    const skip = useMutation({
        mutationFn: (reason: string) => accessesApi.skipStep(step.id, reason),
        onSuccess: (answer) => {
            setNote('');
            setSkipping(false);
            settled(answer);
        },
        onError: (error: Error) =>
            toast.error(error.message || `Не вдалося пропустити «${step.title}»`, 6000),
    });

    const busy = done.isPending || skip.isPending;
    const reason = note.trim();

    return (
        <li className="flex flex-col gap-2 border-b border-line py-2 last:border-b-0">
            <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
                <div className="min-w-0 flex-1">
                    <p
                        className={`m-0 text-sm ${step.status === 'open' ? 'font-semibold text-ink' : 'text-ink-muted'}`}
                    >
                        {step.title}
                    </p>
                    <p className="m-0 text-xs text-ink-muted tabular-nums">{stepLine(step)}</p>
                    {step.status === 'open' && step.google_account && (
                        <GoogleAccountFacts account={step.google_account} />
                    )}
                    {step.status === 'open' && step.can_act && step.mailbox && (
                        <MailboxSteps step={step} mailbox={step.mailbox} />
                    )}
                </div>
                {step.overdue && (
                    <Badge tone="danger" size="sm">
                        прострочено
                    </Badge>
                )}
                {step.can_act && !skipping && (
                    <div className="flex flex-wrap gap-2">
                        {step.auto && (
                            <Button
                                size="sm"
                                disabled={busy}
                                onClick={() => onAuto({ step, person })}
                            >
                                Змінити автоматично
                            </Button>
                        )}
                        <Button
                            size="sm"
                            variant={step.auto ? 'secondary' : 'primary'}
                            isLoading={done.isPending}
                            disabled={busy}
                            onClick={() => done.mutate()}
                        >
                            {step.mailbox ? 'Пароль змінено' : 'Виконано'}
                        </Button>
                        <Button
                            size="sm"
                            variant="secondary"
                            disabled={busy}
                            onClick={() => setSkipping(true)}
                        >
                            Пропустити — чому?
                        </Button>
                    </div>
                )}
            </div>
            {skipping && (
                <form
                    className="flex flex-col gap-2 sm:flex-row sm:items-end"
                    onSubmit={(event) => {
                        event.preventDefault();
                        if (reason) skip.mutate(reason);
                    }}
                >
                    <div className="min-w-0 flex-1">
                        <Input
                            label={`Чому пропущено «${step.title}»`}
                            value={note}
                            maxLength={2000}
                            autoFocus
                            {...(reason ? {} : { hint: 'Без причини крок не пропустити' })}
                            onChange={(event) => setNote(event.target.value)}
                        />
                    </div>
                    <div className="flex gap-2">
                        <Button
                            type="submit"
                            size="sm"
                            variant="secondary"
                            isLoading={skip.isPending}
                            disabled={!reason || busy}
                        >
                            Пропустити крок
                        </Button>
                        <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            disabled={skip.isPending}
                            onClick={() => {
                                setSkipping(false);
                                setNote('');
                            }}
                        >
                            Скасувати
                        </Button>
                    </div>
                </form>
            )}
        </li>
    );
}

type Copied = 'idle' | 'copied' | 'failed';

/**
 * The one screen that ever holds a generated password. `result` is dropped the
 * moment the dialog closes; nothing writes it to storage, a query cache or a
 * log.
 */
function RotateDialog({ target, onClose }: { target: AutoTarget; onClose: () => void }) {
    const { step } = target;
    const queryClient = useQueryClient();
    const toast = useToast();
    const [result, setResult] = useState<RotationResult | null>(null);
    const [copied, setCopied] = useState<Copied>('idle');
    const rotate = useMutation({
        mutationFn: () => accessesApi.rotate(step.access_id ?? 0, step.id),
        onSuccess: setResult,
    });

    const finish = () => {
        const closed = result?.checklist_closed ?? false;
        setResult(null);
        if (result) void queryClient.invalidateQueries({ queryKey: accessKeys.all });
        if (closed) {
            toast.info(
                `Список офбордингу «${target.person}» закрито: відкритих кроків не лишилося`,
            );
        }
        onClose();
    };

    const copy = async () => {
        if (!result) return;
        try {
            await navigator.clipboard.writeText(result.password);
            setCopied('copied');
        } catch {
            setCopied('failed');
        }
    };

    return (
        <Modal
            isOpen
            onClose={rotate.isPending ? () => undefined : finish}
            dismissible={!rotate.isPending && !result}
            title={`${result ? 'Новий пароль' : 'Змінити пароль'}: ${step.account ?? ''}`}
            {...(result
                ? {}
                : {
                      description:
                          'Google задасть акаунту новий пароль із 20 знаків і вийде з нього на всіх пристроях. Старий пароль перестане працювати одразу — натискайте, коли можете одразу покласти новий у сховище паролів.',
                  })}
            footer={
                result ? (
                    <Button onClick={finish}>Пароль у сховищі — закрити</Button>
                ) : (
                    <>
                        <Button variant="ghost" onClick={finish} disabled={rotate.isPending}>
                            Скасувати
                        </Button>
                        <Button
                            variant="danger"
                            isLoading={rotate.isPending}
                            onClick={() => rotate.mutate()}
                        >
                            Змінити пароль у Google
                        </Button>
                    </>
                )
            }
        >
            {result ? (
                <div className="flex flex-col gap-3">
                    <p className="m-0 text-sm text-ink">
                        Акаунт <span className="break-all">{step.account}</span>
                    </p>
                    <div className="flex flex-wrap items-center gap-3">
                        <output
                            aria-label="Новий пароль"
                            className="rounded-lg border border-line bg-surface-raised px-3 py-2 font-mono text-lg text-ink select-all break-all"
                        >
                            {result.password}
                        </output>
                        <Button size="sm" variant="secondary" onClick={() => void copy()}>
                            {copied === 'copied' ? 'Скопійовано' : 'Копіювати пароль'}
                        </Button>
                    </div>
                    {copied === 'failed' && (
                        <p role="alert" className="m-0 text-sm text-danger">
                            Браузер не дав скопіювати — виділіть пароль і скопіюйте вручну
                        </p>
                    )}
                    <p className="m-0 text-sm font-semibold text-ink">
                        Скопіюйте у сховище паролів зараз — більше його ніхто не покаже
                    </p>
                    {!result.signed_out && (
                        <p className="m-0 text-sm text-ink">
                            Пароль змінено, але Google не вийшов з акаунта на пристроях. Крок
                            лишається відкритим: вийдіть з усіх пристроїв у консолі адміністратора
                            Google і натисніть «Виконано».
                        </p>
                    )}
                </div>
            ) : (
                <ErrorText error={rotate.error} />
            )}
        </Modal>
    );
}

function ErrorText({ error }: { error: Error | null }) {
    if (!error) return null;
    return (
        <p role="alert" className="m-0 text-sm text-danger">
            {error.message || 'Сервер не відповів — нічого не змінено, спробуйте ще раз'}
        </p>
    );
}

function statusLine(list: OffboardingChecklist): string {
    if (list.status === 'cancelled') {
        return `Скасовано ${stamp(list.closed_at)}: людина повернулася на роботу`;
    }
    if (list.status === 'done') return `Закрито ${stamp(list.closed_at)}: усі кроки пройдено`;
    return `Відкритих кроків: ${list.open_steps} з ${list.total_steps}`;
}

interface OffboardingStepsProps {
    checklists: OffboardingChecklist[];
    /** On the registry's card every list names its person; on the person's card the title does. */
    showPerson: boolean;
}

export default function OffboardingSteps({ checklists, showPerson }: OffboardingStepsProps) {
    // Held here, above the rows: a row may vanish under a re-read while its dialog is open.
    const [auto, setAuto] = useState<AutoTarget | null>(null);
    const closeAuto = () => setAuto(null);

    return (
        <div className="flex flex-col gap-4">
            {auto?.step.auto === 'rotate' && <RotateDialog target={auto} onClose={closeAuto} />}
            {checklists.map((list) => (
                <section
                    key={list.id}
                    aria-label={`Офбординг: ${list.person.full_name}`}
                    className="rounded-lg border border-line px-4 py-3"
                >
                    <header className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                        {showPerson && (
                            <h5 className="m-0 text-sm font-semibold text-ink">
                                {list.person.full_name}
                            </h5>
                        )}
                        <span className="text-xs text-ink-muted tabular-nums">
                            {showPerson ? `від ${day(list.archived_at)} · ` : ''}
                            {statusLine(list)}
                        </span>
                    </header>
                    <ul className="m-0 mt-1 list-none p-0">
                        {list.steps.map((step) => (
                            <StepRow
                                key={step.id}
                                step={step}
                                person={list.person.full_name}
                                onAuto={setAuto}
                            />
                        ))}
                    </ul>
                </section>
            ))}
        </div>
    );
}
