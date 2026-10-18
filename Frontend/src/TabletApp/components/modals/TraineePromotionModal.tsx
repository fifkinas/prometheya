import { useState } from 'react';
import { GraduationCap } from 'lucide-react';

import { Button, Modal, useConfirm, useToast } from '@/components/ui';
import type { TraineePromotion } from '@/api/foreman.api';
import ExtendTrialForm from '@/components/trainee/ExtendTrialForm';
import {
    useExtendTraineePromotionMutation,
    useFailTraineePromotionMutation,
    useResolveTraineePromotionMutation,
} from '@/features/foreman/api/foremanMutations';
import {
    answerFor,
    currentGroup,
    groupKey,
    groupsOf,
    postsIn,
    type PickGroup,
} from '@/lib/traineePick';
import { workingDays, type TrialExtension } from '@/lib/trialProgress';

/**
 * «Коваль Петро» → «Коваль». Names are stored surname first throughout.
 *
 * Local to this dialog, like the copy in `ArchivedWorkersPanel`: the two ask
 * for the word on two different screens, and `lib/roles.ts` — where a shared
 * one would go — is another lane's file this week.
 *
 * TODO(«Л-1» landed): move one copy into `lib/roles.ts` beside `compareWorkers`
 * and delete all three. Three copies of one name-splitting rule is how
 * «Коваль-Петренко» eventually confirms in one dialog and not in another.
 */
function surnameOf(fullName: string): string {
    return fullName.trim().split(/\s+/)[0] ?? fullName.trim();
}

/**
 * «Стажування закінчилось — ким тепер буде ця людина?»
 *
 * The nightly pass counts five days of at least an hour each and opens a row
 * per person whose trial is over. Every one of them arrives here, a trial with
 * a single possible end included — the job used to apply those itself and the
 * owner ended that on 03.09.2026 («день 6 всегда спрашивает»). A machine may
 * notice that five days have passed; what somebody now IS belongs to whoever
 * watched them work, and this dialog is the only way a question leaves.
 *
 * Put only to «Груп лідер» and «Керівник зміни», and closable («Р-17», owner
 * 20.09.2026). It blocked every foreman and senior until then (03.09.2026); the
 * owner narrowed it to the two people who decide and gave them a cross that
 * brings the question back an hour later — `useTraineeSnooze` keeps the hour.
 * The question itself never goes away until it is answered: it is on this
 * tablet again after the hour, and in «Люди» all day.
 *
 * One question at a time, oldest first, with «1 з 3» so the foreman can see the
 * end of it. Whoever answers first answers for every brigade: the list is
 * polled (`useTraineePromotionsQuery`), so a question somebody else closed
 * disappears from this tablet on its own.
 */
export default function TraineePromotionModal({
    promotions,
    onSnooze,
}: {
    promotions: TraineePromotion[];
    /**
     * The cross: every question on the list goes away for an hour. All of
     * them, not the one on screen — hiding only that one would open the next
     * at once, the same lock with an extra tap.
     */
    onSnooze: () => void;
}) {
    // How many this tablet has answered in this sitting, so the counter counts
    // UP. Deriving it from the list alone would read «1 з 3», «1 з 2», «1 з 1»
    // — three questions that never appear to advance.
    const [answered, setAnswered] = useState(0);

    const current = promotions[0];
    if (!current) return null;

    return (
        <PromotionQuestion
            // The key is what clears the chosen post between questions. Without
            // it, answering the first of three would open the second with the
            // first one's answer already selected and the confirm button live —
            // one tap from promoting somebody into a trade nobody picked.
            key={current.id}
            promotion={current}
            position={answered + 1}
            total={answered + promotions.length}
            onAnswered={() => setAnswered((n) => n + 1)}
            onSnooze={onSnooze}
        />
    );
}

/** One pressable row of the pick — a group or a post, full width, glove-sized. */
function choiceClass(selected: boolean): string {
    return [
        'min-h-[52px] w-full rounded-lg border px-4 py-3 text-left',
        'text-base font-medium transition-colors',
        'focus-visible:outline focus-visible:-outline-offset-2',
        'focus-visible:outline-accent',
        selected
            ? 'border-accent bg-accent/15 text-accent-text'
            : 'border-line bg-surface text-ink hover:bg-surface-hover',
    ].join(' ');
}

/**
 * The line under the pick that says what is still missing — so a confirm
 * button that stays grey is never grey without a reason on the screen.
 */
function pickHint(
    hasChoices: boolean,
    group: PickGroup | null,
    chosen: string | null,
    defaultLabel: string,
): string | null {
    if (!hasChoices || chosen) return null;
    if (!group) return 'Оберіть групу, потім — посаду в ній.';
    if (group.default_code) {
        return `Посаду можна не обирати: буде «${defaultLabel}» — типова посада групи.`;
    }
    if (group.code !== null) return 'Оберіть посаду — типової посади в цій групі немає.';
    return null;
}

function PromotionQuestion({
    promotion,
    position,
    total,
    onAnswered,
    onSnooze,
}: {
    promotion: TraineePromotion;
    position: number;
    total: number;
    onAnswered: () => void;
    onSnooze: () => void;
}) {
    const toast = useToast();
    const confirm = useConfirm();
    const resolveMut = useResolveTraineePromotionMutation();
    const failMut = useFailTraineePromotionMutation();
    const extendMut = useExtendTraineePromotionMutation();
    // «Э-2»: the third answer opens its two fields in place of the pick.
    const [extending, setExtending] = useState(false);
    // «Р-20»: the group first, then — optionally — the post inside it.
    const [pickedGroup, setPickedGroup] = useState<string | null>(null);
    const [chosen, setChosen] = useState<string | null>(null);

    const groups = groupsOf(promotion);
    const group = currentGroup(groups, pickedGroup);
    const posts = group ? postsIn(promotion.choices, group) : [];
    const answer = answerFor(group, chosen);
    const defaultLabel = promotion.choices.find((c) => c.code === group?.default_code)?.label ?? '';
    const hint = pickHint(promotion.choices.length > 0, group, chosen, defaultLabel);

    const pickGroup = (next: PickGroup) => {
        setPickedGroup(groupKey(next));
        // A post from the group left behind would ride along with the new one.
        setChosen(null);
    };

    const handleConfirm = async () => {
        if (!answer) return;
        try {
            const result = await resolveMut.mutateAsync({
                promotionId: promotion.id,
                answer,
            });
            onAnswered();
            toast.success(`${result.worker_name} — тепер «${result.chosen_label}»`);
        } catch (e) {
            // A 409 here is not this tablet failing: it means another foreman
            // answered a second earlier. The refetch behind the mutation is
            // what takes the question away; this only says why it went.
            toast.error(e instanceof Error ? e.message : 'Не вдалося зберегти вибір', 6000);
        }
    };

    /**
     * The other ending, and the reason it is typed rather than tapped.
     *
     * «Не пройшов стажування» takes the person off the floor on the spot
     * (owner, 11.09.2026, question 19): they leave every roster, their account
     * stops signing in, and the crew list a foreman is mid-way through loses a
     * name. It is undoable — «Повернути на стажування» in
     * «Люди → Не пройшли стажування» — and the dialog says so, because a
     * confirmation that overstates what it is about teaches people to click
     * past the next one. The word «архів» is not in it: that list is a
     * different list, and the owner asked on 12.09.2026 that it never be
     * written about these people. What it asks for is the surname, off the
     * sentence above it: this button sits beside the ordinary answer on a
     * dialog pressed with a work glove on, and a reflex cannot type a name.
     */
    const handleFailed = async () => {
        const ok = await confirm({
            title: `${promotion.worker_name} не пройшов стажування?`,
            message:
                `Людина зникне з явки на всіх планшетах, і вхід у систему для неї закриється. ` +
                `Картка залишиться в «Люди → Не пройшли стажування» — звідти її можна ` +
                `повернути на стажування.`,
            requireText: surnameOf(promotion.worker_name),
            confirmLabel: 'Так, зняти з роботи',
            danger: true,
        });
        if (!ok) return;
        try {
            const result = await failMut.mutateAsync(promotion.id);
            onAnswered();
            toast.success(`${result.worker_name} — стажування не пройдено.`);
        } catch (e) {
            // Same reading as the promoted path: a 409 is another foreman
            // answering a second earlier, and the refetch is what takes the
            // question away. This only says why it went.
            toast.error(e instanceof Error ? e.message : 'Не вдалося зберегти відповідь', 6000);
        }
    };

    /**
     * «Продовжити стажування» («Э-2»): the question closes, the person stays a
     * trainee, and it comes back after the days. A refusal keeps the fields as
     * typed and says why (invariant 29); only a save closes them.
     */
    const handleExtend = async (extension: TrialExtension) => {
        try {
            const result = await extendMut.mutateAsync({
                promotionId: promotion.id,
                extension,
            });
            onAnswered();
            toast.success(`${result.worker_name} — стажування ${result.chosen_label}.`);
        } catch (e) {
            toast.error(e instanceof Error ? e.message : 'Не вдалося продовжити стажування', 6000);
        }
    };

    const busy = resolveMut.isPending || failMut.isPending || extendMut.isPending;
    const ended = new Date(promotion.ended_on).toLocaleDateString('uk-UA');
    // «Завершити зараз» («Э-3») may open the question with no marked day.
    const served =
        promotion.qualifying_days === 0
            ? 'Жодного відміченого дня'
            : workingDays(promotion.qualifying_days);

    return (
        <Modal
            isOpen
            // Escape, the backdrop and the cross all mean the same thing here:
            // «ask me again in an hour», and the cross says so to a reader.
            onClose={onSnooze}
            closeLabel="Пізніше, через годину"
            // One name, one sentence and two or three posts do not need 672px.
            // The choices are full-width buttons either way, so `lg` bought
            // nothing but a wider gap between the finger and the text.
            size="sm"
            title={
                <span className="flex items-center gap-2">
                    <GraduationCap size={20} aria-hidden="true" />
                    Стажування закінчилось
                </span>
            }
            description={
                total > 1 ? `Питання ${position} з ${total} — відповідайте по черзі` : undefined
            }
            footer={
                // While the extension's fields are open they carry their own
                // two buttons; three more under them would be five answers.
                extending ? undefined : (
                    <div className="flex w-full flex-col-reverse gap-2 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
                        {/* Apart from the ordinary answer, and below it on a
                        phone: this one takes a person off the floor, and two
                        buttons of equal weight side by side is how the wrong
                        one gets pressed. It stays reachable when no post
                        qualifies — that case is exactly when it is the only
                        answer left. Always drawn: the dialog is only ever put
                        to the two ranks that may press it («Р-17»). */}
                        <Button
                            variant="secondary"
                            size="lg"
                            className="w-full sm:w-auto"
                            disabled={busy}
                            onClick={() => void handleFailed()}
                        >
                            Не пройшов стажування
                        </Button>
                        {/* «Э-2», the third answer: not yet ready, neither way. */}
                        <Button
                            variant="outline"
                            size="lg"
                            className="w-full sm:w-auto"
                            disabled={busy}
                            onClick={() => setExtending(true)}
                        >
                            Продовжити стажування
                        </Button>
                        <Button
                            variant="primary"
                            size="lg"
                            // Full width on a phone: this is the answer the
                            // dialog is for, and it is pressed with a work glove on.
                            className="w-full sm:w-auto"
                            disabled={!answer || busy}
                            onClick={handleConfirm}
                        >
                            {resolveMut.isPending ? 'Зберігаємо…' : 'Підтвердити посаду'}
                        </Button>
                    </div>
                )
            }
        >
            <div className="flex flex-col gap-4">
                <div>
                    <p className="text-lg font-semibold tracking-tight text-ink">
                        {promotion.worker_name}
                    </p>
                    <p className="mt-1 text-sm text-ink-muted">
                        {served} на посаді «{promotion.spec_label}». Термін вийшов {ended}.
                    </p>
                </div>

                {extending ? (
                    <ExtendTrialForm
                        defaultDays={promotion.extension_default_days ?? 5}
                        busy={extendMut.isPending}
                        size="lg"
                        onSubmit={(extension) => void handleExtend(extension)}
                        onCancel={() => setExtending(false)}
                    />
                ) : (
                    <div>
                        <p className="mb-2 text-sm font-medium text-ink">
                            Ким він працюватиме далі?
                        </p>
                        {groups.length > 1 && (
                            // The group is the required half of the answer («Р-20»);
                            // with a single group on offer there is nothing to ask.
                            <div className="mb-3">
                                <p className="mb-2 text-sm text-ink-muted">Група посади</p>
                                <div className="grid grid-cols-2 gap-2">
                                    {groups.map((g) => {
                                        const selected =
                                            group !== null && groupKey(g) === groupKey(group);
                                        return (
                                            <button
                                                key={groupKey(g)}
                                                type="button"
                                                aria-pressed={selected}
                                                onClick={() => pickGroup(g)}
                                                className={choiceClass(selected)}
                                            >
                                                {g.label}
                                            </button>
                                        );
                                    })}
                                </div>
                            </div>
                        )}
                        {group && (
                            <div className="flex flex-col gap-2">
                                {groups.length > 1 && (
                                    <p className="text-sm text-ink-muted">Посада</p>
                                )}
                                {posts.map((choice) => {
                                    const selected = chosen === choice.code;
                                    const isDefault = choice.code === group.default_code;
                                    return (
                                        <button
                                            key={choice.code}
                                            type="button"
                                            aria-pressed={selected}
                                            // With a default behind it, a second press
                                            // hands the answer back to the default.
                                            onClick={() =>
                                                setChosen(
                                                    selected && group.default_code
                                                        ? null
                                                        : choice.code,
                                                )
                                            }
                                            className={choiceClass(selected)}
                                        >
                                            {choice.label}
                                            {isDefault && (
                                                <span className="text-sm font-normal text-ink-muted">
                                                    {' '}
                                                    · типова
                                                </span>
                                            )}
                                        </button>
                                    );
                                })}
                            </div>
                        )}
                        {hint && <p className="mt-3 text-sm text-ink-muted">{hint}</p>}
                        {/* The cross is the only way out that is not an answer, and
                        what it does is not obvious from a cross. */}
                        <p className="mt-3 text-sm text-ink-muted">
                            Можна закрити хрестиком — питання повернеться через годину.
                        </p>
                        {promotion.choices.length === 0 && (
                            // The dictionary named posts that no longer qualify —
                            // all retired, or all turned into trial posts of their
                            // own. Nobody can answer this from a tablet, and saying
                            // so is better than an empty box with a dead button.
                            <p className="text-sm text-danger">
                                У довіднику немає жодної придатної посади для цього стажування.
                                Зверніться до керівництва — посаду міняють у панелі керування.
                            </p>
                        )}
                    </div>
                )}
            </div>
        </Modal>
    );
}
