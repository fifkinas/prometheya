import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import {
    accessesApi,
    type OffboardingChecklist,
    type OffboardingStep,
    type StepResult,
} from '@/api/accesses.api';
import { accessKeys } from '@/api/queryKeys';
import { Badge, Button, Input, useToast } from '@/components/ui';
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

function StepRow({ step, person }: { step: OffboardingStep; person: string }) {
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
                        <Button
                            size="sm"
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
    return (
        <div className="flex flex-col gap-4">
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
                            <StepRow key={step.id} step={step} person={list.person.full_name} />
                        ))}
                    </ul>
                </section>
            ))}
        </div>
    );
}
