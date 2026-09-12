import { useState } from 'react';
import { GraduationCap } from 'lucide-react';

import { Button, Modal, useConfirm, useToast } from '@/components/ui';
import type { TraineePromotion } from '@/api/foreman.api';
import {
    useFailTraineePromotionMutation,
    useResolveTraineePromotionMutation,
} from '@/features/foreman/api/foremanMutations';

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
 * Blocking on purpose, and the only dialog in the product that is. Every other
 * modal interrupts something the person chose to start; this one interrupts
 * them for something the plant has been paying for since the sixth day — a
 * trainee's low rate against somebody who stopped being a trainee. A dialog
 * that can be waved away is a dialog that is waved away every morning.
 *
 * One question at a time, oldest first, with «1 з 3» so the foreman can see the
 * end of it. Whoever answers first answers for every brigade: the list is
 * polled (`useTraineePromotionsQuery`), so a question somebody else closed
 * disappears from this tablet on its own.
 */
export default function TraineePromotionModal({ promotions }: { promotions: TraineePromotion[] }) {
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
        />
    );
}

/** Nothing closes this dialog but an answer; the primitive still wants a handler. */
const stayOpen = () => undefined;

function PromotionQuestion({
    promotion,
    position,
    total,
    onAnswered,
}: {
    promotion: TraineePromotion;
    position: number;
    total: number;
    onAnswered: () => void;
}) {
    const toast = useToast();
    const confirm = useConfirm();
    const resolveMut = useResolveTraineePromotionMutation();
    const failMut = useFailTraineePromotionMutation();
    const [chosen, setChosen] = useState<string | null>(null);

    const handleConfirm = async () => {
        if (!chosen) return;
        try {
            const result = await resolveMut.mutateAsync({
                promotionId: promotion.id,
                chosenSpec: chosen,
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
     * «Не пройшов стажування» archives the person on the spot (owner,
     * 11.09.2026, question 19): they leave every roster, their account stops
     * signing in, and the crew list a foreman is mid-way through loses a name.
     * It is undoable — «Повернути у штат» in «Люди → Архів» — and the dialog
     * says so, because a confirmation that overstates what it is about teaches
     * people to click past the next one. What it asks for is the surname, off
     * the sentence above it: this button sits beside the ordinary answer on a
     * dialog pressed with a work glove on, and a reflex cannot type a name.
     */
    const handleFailed = async () => {
        const ok = await confirm({
            title: `${promotion.worker_name} не пройшов стажування?`,
            message:
                `Картка піде в архів із причиною «Не пройшов стажування», і людина зникне ` +
                `з явки на всіх планшетах. Повернути її у штат можна в «Люди → Архів».`,
            requireText: surnameOf(promotion.worker_name),
            confirmLabel: 'В архів',
            danger: true,
        });
        if (!ok) return;
        try {
            const result = await failMut.mutateAsync(promotion.id);
            onAnswered();
            toast.success(`${result.worker_name} — в архіві, стажування не пройдено`);
        } catch (e) {
            // Same reading as the promoted path: a 409 is another foreman
            // answering a second earlier, and the refetch is what takes the
            // question away. This only says why it went.
            toast.error(e instanceof Error ? e.message : 'Не вдалося зберегти відповідь', 6000);
        }
    };

    const busy = resolveMut.isPending || failMut.isPending;
    const ended = new Date(promotion.ended_on).toLocaleDateString('uk-UA');

    return (
        <Modal
            isOpen
            onClose={stayOpen}
            // No Escape, no backdrop, no cross in the header.
            dismissible={false}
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
                <div className="flex w-full flex-col-reverse gap-2 sm:flex-row sm:items-center sm:justify-between">
                    {/* Apart from the ordinary answer, and below it on a
                        phone: this one archives a person, and two buttons of
                        equal weight side by side is how the wrong one gets
                        pressed. It stays reachable when no post qualifies —
                        that case is exactly when it is the only answer left. */}
                    <Button
                        variant="secondary"
                        size="lg"
                        className="w-full sm:w-auto"
                        disabled={busy}
                        onClick={() => void handleFailed()}
                    >
                        Не пройшов стажування
                    </Button>
                    <Button
                        variant="primary"
                        size="lg"
                        // Full width on a phone: this is the one button of a
                        // dialog nothing else can close, and it is pressed with
                        // a work glove on.
                        className="w-full sm:w-auto"
                        disabled={!chosen || busy}
                        onClick={handleConfirm}
                    >
                        {resolveMut.isPending ? 'Зберігаємо…' : 'Підтвердити посаду'}
                    </Button>
                </div>
            }
        >
            <div className="flex flex-col gap-4">
                <div>
                    <p className="text-lg font-semibold tracking-tight text-ink">
                        {promotion.worker_name}
                    </p>
                    <p className="mt-1 text-sm text-ink-muted">
                        {promotion.qualifying_days} робочих днів на посаді «{promotion.spec_label}».
                        Термін вийшов {ended}.
                    </p>
                </div>

                <div>
                    <p className="mb-2 text-sm font-medium text-ink">Ким він працюватиме далі?</p>
                    <div className="flex flex-col gap-2">
                        {promotion.choices.map((choice) => {
                            const selected = chosen === choice.code;
                            return (
                                <button
                                    key={choice.code}
                                    type="button"
                                    aria-pressed={selected}
                                    onClick={() => setChosen(choice.code)}
                                    className={[
                                        'min-h-[52px] w-full rounded-lg border px-4 py-3 text-left',
                                        'text-base font-medium transition-colors',
                                        'focus-visible:outline focus-visible:-outline-offset-2',
                                        'focus-visible:outline-accent',
                                        selected
                                            ? 'border-accent bg-accent/15 text-accent-text'
                                            : 'border-line bg-surface text-ink hover:bg-surface-hover',
                                    ].join(' ')}
                                >
                                    {choice.label}
                                </button>
                            );
                        })}
                    </div>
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
            </div>
        </Modal>
    );
}
