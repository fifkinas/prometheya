import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import {
    accessesApi,
    type OffboardingChecklist,
    type OffboardingStep,
    type RotationResult,
    type StepResult,
    type SuspensionResult,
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
 * reader holds MANAGE_ACCESSES), a third button lets Google close the step — a
 * shared mailbox gets a new password, the leaver's own account is suspended.
 * Both cannot be taken back from here, so both open a dialog that says what
 * will happen. The new password is shown in that dialog once: it lives in this
 * component's state only, the dialog cannot be dismissed by a stray click
 * while it is on screen, and the checklists are re-read only after it closes —
 * the registry's card lists open checklists only, and re-reading earlier would
 * unmount the row together with the one copy of the password.
 */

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
                                {step.auto === 'rotate'
                                    ? 'Змінити автоматично'
                                    : 'Призупинити автоматично'}
                            </Button>
                        )}
                        <Button
                            size="sm"
                            variant={step.auto ? 'secondary' : 'primary'}
                            isLoading={done.isPending}
                            disabled={busy}
                            onClick={() => done.mutate()}
                        >
                            Виконано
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

function SuspendDialog({ target, onClose }: { target: AutoTarget; onClose: () => void }) {
    const { step } = target;
    const queryClient = useQueryClient();
    const toast = useToast();
    const [answer, setAnswer] = useState<SuspensionResult | null>(null);
    const suspend = useMutation({
        mutationFn: () => accessesApi.suspend(step.id),
        onSuccess: (result) => {
            void queryClient.invalidateQueries({ queryKey: accessKeys.all });
            if (result.checklist_closed) {
                toast.info(
                    `Список офбордингу «${target.person}» закрито: відкритих кроків не лишилося`,
                );
            }
            // A closed step is the visible result; a half-done one stays on screen to say so.
            if (result.step_closed) onClose();
            else setAnswer(result);
        },
    });

    return (
        <Modal
            isOpen
            onClose={suspend.isPending ? () => undefined : onClose}
            dismissible={!suspend.isPending}
            title={`Призупинити акаунт: ${step.account ?? ''}`}
            description="Google призупинить акаунт і вийде з нього на всіх пристроях. Акаунт не видаляється: якщо людина повернеться, його вмикають у консолі адміністратора Google — сайт сам цього не робить."
            footer={
                answer ? (
                    <Button onClick={onClose}>Закрити</Button>
                ) : (
                    <>
                        <Button variant="ghost" onClick={onClose} disabled={suspend.isPending}>
                            Скасувати
                        </Button>
                        <Button
                            variant="danger"
                            isLoading={suspend.isPending}
                            onClick={() => suspend.mutate()}
                        >
                            Призупинити акаунт
                        </Button>
                    </>
                )
            }
        >
            {answer ? (
                <p className="m-0 text-sm text-ink">
                    Акаунт призупинено, але Google не вийшов з нього на пристроях. Крок лишається
                    відкритим: вийдіть з усіх пристроїв у консолі адміністратора Google і натисніть
                    «Виконано».
                </p>
            ) : (
                <ErrorText error={suspend.error} />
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
            {auto?.step.auto === 'suspend' && <SuspendDialog target={auto} onClose={closeAuto} />}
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
