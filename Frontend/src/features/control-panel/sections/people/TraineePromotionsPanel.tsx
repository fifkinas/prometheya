import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { GraduationCap } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import { staffApi, type TraineePromotion } from '@/api/staff.api';
import { directorKeys, staffKeys } from '@/api/queryKeys';
import ExtendTrialForm from '@/components/trainee/ExtendTrialForm';
import { Button, Card, CardHeader, Input, Select, useConfirm, useToast } from '@/components/ui';
import { formatFullDate } from '@/lib/date';
import {
    REASON_MAX_LENGTH,
    dayAndMonth,
    extensionNote,
    trialCount,
    workingDays,
    type TrialExtension,
} from '@/lib/trialProgress';
import {
    answerFor,
    answerLabel,
    currentGroup,
    groupKey,
    groupsOf,
    postsIn,
    type TraineeAnswer,
} from '@/lib/traineePick';

interface TraineePromotionsPanelProps {
    /**
     * The roster this section already holds — read, never fetched again, and
     * only to say since when somebody has been interning. The question itself
     * carries no start date, because the tablets that also ask it are shown no
     * office columns at all.
     */
    workers: StaffMember[];
    /** The section's own roster refetch: a promotion moves the person in it. */
    loadData: () => void;
    /**
     * Whether «Не пройшов стажування» is this viewer's to press — «Груп лідер»
     * and above since 20.09.2026 («Р-17»). HR registers trainees and still
     * promotes them here; the other ending is not hers, and the button the
     * service would refuse is not drawn.
     */
    mayEndTrial?: boolean;
}

/**
 * «Стажування закінчилось — ким тепер буде ця людина?», in the panel.
 *
 * The same questions the tablets of «Груп лідер» and «Керівник зміни» put up
 * («Р-17»), opened by the same nightly pass and closed by the same service —
 * one list behind two doors, so neither can drift from the other. The office
 * door exists because HR sits here all day and the leads are on the floor: a
 * question only a tablet could answer waits for somebody to walk to one, and
 * every day it waits is a day the plant pays the trainee rate to somebody who
 * stopped being a trainee.
 *
 * Not a dialog, unlike the tablet's. There the modal is right — a lead opens
 * the panel to hand in a shift and would otherwise never look at this. Here the
 * reader came to «Люди» on purpose, and a section that seizes the screen before
 * they can reach the person they came for would be answering a question nobody
 * asked yet; the count on «Люди» is what tells the two leads it is waiting.
 *
 * Renders nothing at all when nothing is waiting, exactly like
 * «Стажування закінчено» beside it: this is an interruption in somebody else's
 * section, and on the ordinary day when no trial has ended it has no business
 * taking up room. An error still speaks, though — a panel that vanished on a
 * failed request would say «нікого немає», which is a claim it cannot make.
 */
export default function TraineePromotionsPanel({
    workers,
    loadData,
    mayEndTrial = false,
}: TraineePromotionsPanelProps) {
    const { data, isLoading, isError, error } = useQuery({
        queryKey: staffKeys.traineePromotions(),
        queryFn: staffApi.getTraineePromotions,
    });

    const rows = data ?? [];
    if (!isError && (isLoading || rows.length === 0)) return null;

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <GraduationCap size={16} aria-hidden="true" />
                        Стажування закінчилось
                        {rows.length > 0 && (
                            <span className="rounded-full bg-warning/15 px-2 py-0.5 text-sm font-semibold text-warning">
                                {rows.length}
                            </span>
                        )}
                    </span>
                }
                subtitle="Відпрацювали випробувальний термін. Оберіть посаду — питання зникне і з планшетів"
            />

            {isError ? (
                <div
                    role="alert"
                    className="rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                >
                    {error instanceof Error ? error.message : 'Не вдалося отримати список'}
                </div>
            ) : (
                <ul className="m-0 flex list-none flex-col gap-3 p-0">
                    {rows.map((promotion) => (
                        <li key={promotion.id} className="min-w-0">
                            <PromotionRow
                                promotion={promotion}
                                person={workers.find((w) => w.id === promotion.worker_id) ?? null}
                                loadData={loadData}
                                mayEndTrial={mayEndTrial}
                            />
                        </li>
                    ))}
                </ul>
            )}
        </Card>
    );
}

/**
 * «Коваль Петро» → «Коваль». Names are stored surname first throughout.
 *
 * Local to this panel, like the copy in the tablet's dialog: both ask for the
 * word before archiving somebody, and `lib/roles.ts` — where one shared helper
 * would live — is another lane's file this week.
 *
 * TODO(«Л-1» landed): move one copy into `lib/roles.ts` beside `compareWorkers`
 * and delete all three, so the challenge cannot split «Коваль-Петренко» one way
 * here and another way on the tablet.
 */
function surnameOf(fullName: string): string {
    return fullName.trim().split(/\s+/)[0] ?? fullName.trim();
}

function PromotionRow({
    promotion,
    person,
    loadData,
    mayEndTrial,
}: {
    promotion: TraineePromotion;
    person: StaffMember | null;
    loadData: () => void;
    mayEndTrial: boolean;
}) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    // «Р-20»: the group first, then — optionally — the post inside it; ''
    // means «the group's типова посада» once a group with one is picked.
    const [pickedGroup, setPickedGroup] = useState<string | null>(null);
    const [chosen, setChosen] = useState('');
    // «Э-2»: the third answer's two fields, opened under the row.
    const [extending, setExtending] = useState(false);

    const groups = groupsOf(promotion);
    const group = currentGroup(groups, pickedGroup);
    const posts = group ? postsIn(promotion.choices, group) : [];
    const answer = answerFor(group, chosen || null);
    const defaultLabel = promotion.choices.find((c) => c.code === group?.default_code)?.label ?? '';

    const resolveMut = useMutation({
        mutationFn: (picked: TraineeAnswer) =>
            staffApi.resolveTraineePromotion(promotion.id, picked),
        onSuccess: (result) => {
            setChosen('');
            setPickedGroup(null);
            void queryClient.invalidateQueries({ queryKey: staffKeys.traineePromotions() });
            // The promotion applies the new post's base rights and wipes the
            // personal deviations (D1), so a dossier open on this person is
            // holding a matrix that is now wrong.
            if (promotion.worker_id !== null) {
                void queryClient.invalidateQueries({
                    queryKey: staffKeys.workerRights(promotion.worker_id),
                });
            }
            // The post decides where somebody stands in every roster
            // (invariant 28), so the list beside this panel has moved.
            loadData();
            toast.success(`${result.worker_name} — тепер «${result.chosen_label}»`);
        },
        // A 409 here is another door answering a second earlier, and a 404 is
        // a card deleted under the question. Neither is this screen failing,
        // and neither may be reported as a save that worked (invariant 29) —
        // the refetch above takes the row away, this says why it went.
        onError: (e: Error) => toast.error(e.message || 'Не вдалося зберегти вибір', 6000),
    });

    const failMut = useMutation({
        mutationFn: () => staffApi.failTraineePromotion(promotion.id),
        onSuccess: (result) => {
            void queryClient.invalidateQueries({ queryKey: staffKeys.traineePromotions() });
            // «Не пройшли стажування» is the list this person just joined —
            // not «Архів», which no longer carries them at all («К-N16b»).
            void queryClient.invalidateQueries({ queryKey: directorKeys.failedTrainees() });
            loadData();
            toast.success(
                `${result.worker_name} — стажування не пройдено. Картка у вкладці «Не пройшли стажування».`,
            );
        },
        onError: (e: Error) => toast.error(e.message || 'Не вдалося зберегти відповідь', 6000),
    });

    // «Продовжити стажування» («Э-2»). The fields close only on a save; a
    // refusal keeps them as typed and says why (invariant 29).
    const extendMut = useMutation({
        mutationFn: (extension: TrialExtension) =>
            staffApi.extendTraineePromotion(promotion.id, extension),
        onSuccess: (result) => {
            setExtending(false);
            void queryClient.invalidateQueries({ queryKey: staffKeys.traineePromotions() });
            // The roster's «день N з M» restarts at «0 з N».
            loadData();
            toast.success(`${result.worker_name} — стажування ${result.chosen_label}`);
        },
        onError: (e: Error) => toast.error(e.message || 'Не вдалося продовжити стажування', 6000),
    });
    const busy = resolveMut.isPending || failMut.isPending || extendMut.isPending;

    /**
     * «Не пройшов стажування» — the ending that takes the person off the floor.
     *
     * The owner, 11.09.2026 (question 19): a failed trial ends the person's
     * working day the same minute. On 12.09.2026 he added where they land:
     * their own «Не пройшли стажування», never «Архів» — so the dialog names
     * that tab and the word «архів» does not appear in it. Undoable from
     * there, and the dialog says so rather than borrowing the language of a
     * delete — but it still asks for the surname, because this button stands
     * beside an ordinary one on a screen HR works through all day.
     */
    const handleFailed = async () => {
        const ok = await confirm({
            title: `${promotion.worker_name} не пройшов стажування?`,
            message:
                `Людина зникне з явки й з планшетів бригадирів, вхід у систему для неї ` +
                `закриється. Картка залишиться у вкладці «Не пройшли стажування» — звідти ` +
                `її можна повернути на стажування.`,
            requireText: surnameOf(promotion.worker_name),
            // Names the act rather than the place: the place is no longer an
            // archive, and «В архів» on this button was the last screen still
            // saying so.
            confirmLabel: 'Так, зняти з роботи',
            danger: true,
        });
        if (ok) failMut.mutate();
    };

    const handleConfirm = async () => {
        if (!answer) return;
        const label = answerLabel(promotion.choices, answer, group);
        const ok = await confirm({
            title: 'Змінити посаду?',
            message:
                `${promotion.worker_name}: посада зміниться з «${promotion.spec_label}» на ` +
                `«${label}», а права стануть базовими для нової посади — особисті галочки буде знято. ` +
                'Питання зникне з планшетів усіх бригадирів.',
            confirmLabel: 'Так, змінити посаду',
        });
        if (ok) resolveMut.mutate(answer);
    };

    const started = person?.internship_started_on ?? null;
    // «Завершити зараз» («Э-3») may open the question with no marked day.
    const days =
        promotion.qualifying_days === 0
            ? 'Жодного відміченого дня'
            : workingDays(promotion.qualifying_days);

    return (
        <div className="flex flex-col gap-3 rounded-lg border border-line bg-surface-raised px-4 py-3">
            <div className="min-w-0">
                <p className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1">
                    <span className="min-w-0 truncate text-base font-semibold text-ink">
                        {promotion.worker_name}
                    </span>
                    {person && (
                        <span className="shrink-0 font-mono text-xs text-ink-muted">
                            № {person.unique_code}
                        </span>
                    )}
                </p>
                <p className="mt-0.5 text-sm text-ink-muted">
                    {/* The start date only when the card actually carries one:
                        it rides on export_salary, and a viewer without the
                        right sees the rest of the sentence unchanged. */}
                    {started && `Стажується з ${formatFullDate(started)}. `}
                    {days} на посаді «{promotion.spec_label}». Термін вийшов{' '}
                    {formatFullDate(promotion.ended_on)}.
                </p>
            </div>

            {promotion.choices.length === 0 ? (
                // Every post the dictionary named for this trial has since been
                // retired or turned into a trial post of its own. Nothing here
                // can be chosen, and saying so beats a dead dropdown.
                <p className="text-sm font-medium text-danger">
                    У довіднику немає жодної придатної посади для цього стажування. Додайте або
                    поверніть посаду в «Довіднику посад», або призначте її вручну в картці людини.
                </p>
            ) : (
                <div className="flex flex-wrap items-end gap-3">
                    {/* The fields carry their own full width, so the sizing
                        belongs on a wrapper rather than on the <select>. */}
                    {groups.length > 1 && (
                        <div className="min-w-[180px] flex-1">
                            <Select
                                label="Група посади"
                                selectSize="sm"
                                placeholder="Оберіть групу"
                                options={groups.map((g) => ({
                                    value: groupKey(g),
                                    label: g.label,
                                }))}
                                value={pickedGroup ?? ''}
                                onChange={(e) => {
                                    setPickedGroup(e.target.value);
                                    setChosen('');
                                }}
                            />
                        </div>
                    )}
                    {group && (
                        <div className="min-w-[200px] flex-1">
                            <Select
                                label="Нова посада"
                                selectSize="sm"
                                className="font-semibold"
                                // With a default, the empty option IS an answer
                                // and says which post it is; without one it is
                                // the prompt, and cannot be picked.
                                {...(group.default_code ? {} : { placeholder: 'Оберіть посаду' })}
                                options={[
                                    ...(group.default_code
                                        ? [{ value: '', label: `Типова — ${defaultLabel}` }]
                                        : []),
                                    ...posts
                                        .filter((c) => c.code !== group.default_code)
                                        .map((c) => ({ value: c.code, label: c.label })),
                                ]}
                                value={chosen}
                                onChange={(e) => setChosen(e.target.value)}
                            />
                        </div>
                    )}
                    <Button
                        variant="primary"
                        disabled={!answer || extendMut.isPending}
                        isLoading={resolveMut.isPending}
                        onClick={() => void handleConfirm()}
                    >
                        Змінити посаду
                    </Button>
                </div>
            )}

            {/* Outside the branch above on purpose: when the dictionary offers
                no post at all, this is the only answer left, and it is exactly
                then that it must still be reachable. Below «Груп лідер» the
                line says who presses it rather than leaving a gap («Р-17»). */}
            {extending && (
                <ExtendTrialForm
                    defaultDays={promotion.extension_default_days ?? 5}
                    busy={extendMut.isPending}
                    onSubmit={(extension) => extendMut.mutate(extension)}
                    onCancel={() => setExtending(false)}
                />
            )}

            <div className="flex flex-wrap items-center justify-end gap-2">
                {/* «Э-2»: whoever answers the question here may extend it —
                    the office door's own right, no rank (decision 7). */}
                {!extending && (
                    <Button variant="outline" disabled={busy} onClick={() => setExtending(true)}>
                        Продовжити стажування
                    </Button>
                )}
                {mayEndTrial ? (
                    <Button
                        variant="secondary"
                        disabled={resolveMut.isPending || extendMut.isPending}
                        isLoading={failMut.isPending}
                        onClick={() => void handleFailed()}
                    >
                        Не пройшов стажування
                    </Button>
                ) : (
                    <p className="text-sm text-ink-muted">
                        Позначити «Не пройшов стажування» може груп лідер або вище.
                    </p>
                )}
            </div>
        </div>
    );
}

/**
 * «Стажування триває» — everybody on a trainee post whose stage is still
 * running, with «день N з M» beside «триває» («Э-4»), and the office's early
 * end («Э-3», «Завершити стажування зараз»).
 *
 * Built off the roster this section already holds: the server ships each
 * trainee's `trial`, counted by the night's own query, so this list and the
 * night cannot disagree about who has how many days. A person whose stage
 * has ended is not here — they are in «Стажування закінчилось» above, waiting
 * for an answer. Renders nothing when nobody is on a trainee post.
 */
export function TraineeStagesPanel({
    workers,
    loadData,
}: {
    workers: StaffMember[];
    loadData: () => void;
}) {
    const running = workers.filter((w) => w.trial && !w.trial.waiting);
    if (running.length === 0) return null;

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <GraduationCap size={16} aria-hidden="true" />
                        Стажування триває
                        <span className="rounded-full bg-surface-hover px-2 py-0.5 text-sm font-semibold text-ink-muted">
                            {running.length}
                        </span>
                    </span>
                }
                subtitle="Рахуються відмічені дні з годиною роботи на стажерській посаді — вихідні теж, якщо людину відмітили"
            />
            <ul className="m-0 flex list-none flex-col gap-3 p-0">
                {running.map((worker) => (
                    <li key={worker.id} className="min-w-0">
                        <StageRow worker={worker} loadData={loadData} />
                    </li>
                ))}
            </ul>
        </Card>
    );
}

function StageRow({ worker, loadData }: { worker: StaffMember; loadData: () => void }) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [ending, setEnding] = useState(false);
    const [reason, setReason] = useState('');
    const trial = worker.trial;

    const endMut = useMutation({
        mutationFn: (text: string) => staffApi.endTraineeStage(worker.id, text),
        onSuccess: (result) => {
            setEnding(false);
            setReason('');
            void queryClient.invalidateQueries({ queryKey: staffKeys.traineePromotions() });
            loadData();
            toast.success(
                `${result.worker_name}: стажування завершено достроково — питання на планшетах і в «Стажування закінчилось»`,
            );
        },
        // A 409 is a question that already opened — the night, or another
        // tab a moment earlier. Never reported as done (invariant 29).
        onError: (e: Error) => toast.error(e.message || 'Не вдалося завершити стажування', 6000),
    });

    if (!trial) return null;
    const text = reason.trim();
    const dates =
        trial.days === 0
            ? 'жодного відміченого дня'
            : `відмічені ${trial.dates.map(dayAndMonth).join(', ')}`;

    return (
        <div className="flex flex-col gap-3 rounded-lg border border-line bg-surface-raised px-4 py-3">
            <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                <span className="min-w-0 truncate text-base font-semibold text-ink">
                    {worker.full_name}
                </span>
                <span className="shrink-0 text-sm text-ink-muted">
                    триває ·{' '}
                    <span className="font-semibold text-ink">
                        день {trialCount(trial.days, trial.required)}
                    </span>
                </span>
            </div>
            <p className="text-sm text-ink-muted">
                {dates}
                {extensionNote(trial)}
            </p>

            {ending ? (
                <form
                    className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-3"
                    aria-label="Дострокове завершення стажування"
                    onSubmit={(e) => {
                        e.preventDefault();
                        if (text) endMut.mutate(text);
                    }}
                >
                    <Input
                        label="Причина"
                        maxLength={REASON_MAX_LENGTH}
                        placeholder="Наприклад: готова працювати самостійно"
                        value={reason}
                        onChange={(e) => setReason(e.target.value)}
                    />
                    <p className="text-sm text-ink-muted">
                        {text
                            ? 'Питання «ким тепер буде ця людина» відкриється сьогодні — на планшетах і тут, вище.'
                            : 'Вкажіть причину — вона піде в журнал і в повідомлення.'}
                    </p>
                    <div className="flex flex-wrap justify-end gap-2">
                        <Button
                            type="button"
                            variant="ghost"
                            disabled={endMut.isPending}
                            onClick={() => setEnding(false)}
                        >
                            Скасувати
                        </Button>
                        <Button
                            type="submit"
                            variant="primary"
                            disabled={!text}
                            isLoading={endMut.isPending}
                        >
                            Завершити зараз
                        </Button>
                    </div>
                </form>
            ) : (
                <div className="flex justify-end">
                    <Button variant="outline" onClick={() => setEnding(true)}>
                        Завершити стажування зараз
                    </Button>
                </div>
            )}
        </div>
    );
}
