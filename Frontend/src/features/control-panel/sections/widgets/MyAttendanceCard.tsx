import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Clock, Lock } from 'lucide-react';

import { authApi } from '@/api/authService';
import { authKeys, directorKeys } from '@/api/queryKeys';
import { Button, Card, Input, Select, Switch, useToast } from '@/components/ui';
import { plural } from '@/lib/plural';

const MINUTE_OPTIONS = [
    { value: 0, label: '00' },
    { value: 15, label: '15' },
    { value: 30, label: '30' },
    { value: 45, label: '45' },
];

/**
 * «Х-10»: the one case where a saved mark is not yet on the board — the person
 * runs a draft with a real crew in it, and the crew goes in together.
 */
function crewSentence(count: number): string {
    return count > 0
        ? `Ви ведете зміну з бригадою (${count} відмічено): ваша явка піде разом із нею після «Зберегти зміну».`
        : 'Ви ведете зміну з бригадою: ваша явка піде разом із нею після «Зберегти зміну».';
}

/**
 * «ДФ-3»: a supervisor's own mark is counted at once; the marks of other people
 * he touched in his book are not, until he hands the book in.
 */
function draftOthersSentence(count: number): string {
    const marks = plural(count, 'відмітка', 'відмітки', 'відміток');
    return (
        `У вашій чернетці «Зміна › Години» — ${count} ${marks} інших людей. ` +
        'Вони не зараховані, доки ви не натиснете там «Зберегти зміну». ' +
        'Одну людину можна зарахувати й без здачі — з її картки, блок «Явка».'
    );
}

/**
 * «Моя явка сьогодні»: the reader's own hours, recorded from the panel.
 *
 * A foreman answers this on the tablet, where he is already ticking off his
 * crew. Nobody above him ever opens that screen — a senior between shifts, HR,
 * the director — so until 27.08.2026 their days simply were not in the
 * timesheet, and the owner asked for a place to say so.
 *
 * The card renders only when there is something to render: the server decides
 * whether this person may mark themselves («Може відмічати себе» plus the rank
 * floor under it), and a panel that shows a disabled form to everybody who may
 * not is a control that teaches people to ignore it.
 */
export default function MyAttendanceCard() {
    const queryClient = useQueryClient();
    const toast = useToast();

    const query = useQuery({
        queryKey: authKeys.myAttendance(),
        queryFn: authApi.getMyAttendance,
        // Once a minute is far more often than a day is re-decided; the point
        // of a refetch at all is that the same person may have marked
        // themselves from the tablet a moment ago.
        staleTime: 60_000,
    });

    const data = query.data;

    /**
     * What has been typed here but not saved, and which answer it was typed on
     * top of.
     *
     * The `key` is the whole point. The same person can mark themselves from
     * the tablet, and a director can settle the day from the HR calendar; when
     * either lands, `marked_at` moves and this draft is silently discarded
     * rather than being saved back over a newer decision. Keeping the stamp
     * beside the edit answers that in a render, with no effect resetting state
     * one frame after the screen has already shown the stale figure.
     */
    const [draft, setDraft] = useState<{
        key: string | null;
        hours: string;
        minutes: number;
        present: boolean;
    } | null>(null);

    const answered = data?.marked_at ?? null;
    const mine = draft?.key === answered ? draft : null;

    // Whatever was typed, falling back to what the day already says.
    const shownHours = mine?.hours ?? String(data?.hours ?? 9);
    const shownMinutes = mine?.minutes ?? data?.minutes ?? 0;
    const shownPresent = mine?.present ?? data?.is_present ?? true;

    const edit = (patch: Partial<{ hours: string; minutes: number; present: boolean }>) =>
        setDraft({
            key: answered,
            hours: shownHours,
            minutes: shownMinutes,
            present: shownPresent,
            ...patch,
        });

    const save = useMutation({
        mutationFn: () =>
            authApi.markMyAttendance({
                is_present: shownPresent,
                hours: shownPresent ? Number(shownHours) || 0 : 0,
                minutes: shownPresent ? shownMinutes : 0,
            }),
        onSuccess: (next) => {
            queryClient.setQueryData(authKeys.myAttendance(), next);
            // The roster and the HR calendar are now one mark out of date.
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            toast.success(
                next.is_present
                    ? `Вашу явку записано: ${next.hours} год ${next.minutes} хв`
                    : 'Вас записано як відсутнього сьогодні',
            );
        },
        onError: (error: Error) => toast.error(error.message),
    });

    // Nothing to show and nothing to offer: not this person's card.
    if (!data || (!data.allowed && !data.marked)) return null;

    const typedHours = Number(shownHours);
    const hoursProblem =
        shownPresent && (!Number.isFinite(typedHours) || typedHours < 0 || typedHours > 24)
            ? 'Годин має бути від 0 до 24'
            : null;
    const readOnly = !data.allowed || data.locked;

    // An unanswered day is drawn as one, the same as the tablet's «Моя явка»
    // block. It is one card among a dozen on «Огляд», and a neutral one is
    // scrolled past — which is how these people's hours went missing from the
    // timesheet in the first place. Only for somebody who can still answer:
    // a locked day, or a card that is read-only because marking is not
    // allowed, is information rather than a task.
    const needsAnswer = !data.marked && !readOnly;
    // «ДФ-3»: the server's answer, not the rank rule repeated here.
    const neverWaits = data.own_never_waits === true;
    const draftOthers = data.draft_others ?? 0;

    return (
        <Card padding="md" className={needsAnswer ? 'border-2 border-warning bg-warning/10' : ''}>
            <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between sm:gap-6">
                <div className="min-w-0">
                    <span
                        className={`flex items-center gap-2 text-sm font-semibold ${
                            needsAnswer ? 'text-warning' : 'text-ink'
                        }`}
                    >
                        <Clock size={16} aria-hidden="true" />
                        {needsAnswer ? 'Відмітьте свою явку' : 'Моя явка сьогодні'}
                    </span>
                    <p className="mt-1 mb-0 text-xs text-ink-muted">
                        {data.marked
                            ? 'Ваш робочий день у табелі. Змініть години, якщо вони інші.'
                            : 'Ваш день ще не в табелі — скільки годин ви сьогодні на заводі?'}
                    </p>
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-2">
                    {shownPresent && (
                        <>
                            <div className="w-16">
                                <Input
                                    inputSize="sm"
                                    aria-label="Мої години"
                                    type="text"
                                    inputMode="numeric"
                                    pattern="[0-9]*"
                                    disabled={readOnly}
                                    value={shownHours}
                                    onChange={(e) => edit({ hours: e.target.value })}
                                    className="tnum h-11 px-2 text-center"
                                />
                            </div>
                            <span
                                aria-hidden="true"
                                className="text-sm font-semibold text-ink-muted"
                            >
                                :
                            </span>
                            <div className="w-[4.75rem]">
                                <Select
                                    selectSize="sm"
                                    aria-label="Мої хвилини"
                                    disabled={readOnly}
                                    value={shownMinutes}
                                    onChange={(e) => edit({ minutes: parseInt(e.target.value) })}
                                    options={MINUTE_OPTIONS}
                                    className="tnum h-11 pl-2 pr-7 text-center"
                                />
                            </div>
                        </>
                    )}
                    <Switch
                        className="shrink-0"
                        label={<span className="sr-only">Я сьогодні на заводі</span>}
                        disabled={readOnly}
                        checked={shownPresent}
                        onChange={(next) => edit({ present: next })}
                    />
                    {!readOnly && (
                        <Button
                            size="sm"
                            className="md:min-h-11"
                            disabled={save.isPending || Boolean(hoursProblem)}
                            onClick={() => save.mutate()}
                        >
                            {save.isPending ? 'Зберігаю…' : 'Зберегти'}
                        </Button>
                    )}
                </div>
            </div>

            {hoursProblem && (
                <p role="alert" className="mt-3 mb-0 text-xs text-danger">
                    {hoursProblem}
                </p>
            )}

            {/* «ДФ-1b», narrowed by «Х-10» (29.10.2026): saved, and still not
                on the board — but only when the person really runs a crew in
                that draft. A draft of untouched prefills is collapsed by the
                server and reads as a plain saved mark; the sentence names the
                crew and the act that hands it in. */}
            {!neverWaits && data.marked && data.shift_status === 'draft' && (
                <p className="mt-3 mb-0 text-xs text-warning">
                    {crewSentence(data.crew_count ?? 0)}
                </p>
            )}

            {/* «ДФ-3»: a supervisor's own mark never waits in a draft. A row
                still in one was written under the old rule (the deploy day);
                one more save moves it. */}
            {neverWaits && data.marked && data.shift_status === 'draft' && (
                <p className="mt-3 mb-0 text-xs text-warning">
                    Ваша явка збережена в чернетці й ще не зарахована — натисніть «Зберегти» ще раз.
                </p>
            )}

            {neverWaits && draftOthers > 0 && (
                <p className="mt-3 mb-0 text-xs text-ink-muted">
                    {draftOthersSentence(draftOthers)}
                </p>
            )}

            {data.locked && (
                <p className="mt-3 mb-0 flex items-center gap-2 text-xs text-warning">
                    <Lock size={14} aria-hidden="true" className="shrink-0" />
                    Вашу явку закріпив керівник — змінити її може лише він.
                </p>
            )}

            {!data.allowed && !data.locked && (
                <p className="mt-3 mb-0 text-xs text-ink-muted">
                    Відмічати себе вам не дозволено — день записав хтось інший.
                </p>
            )}
        </Card>
    );
}
