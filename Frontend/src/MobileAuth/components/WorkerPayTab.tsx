import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
    Banknote,
    ChevronLeft,
    ChevronRight,
    Loader2,
    MessageCircleQuestion,
    TrendingUp,
} from 'lucide-react';

import { authApi } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';
import {
    debtCounted,
    payStateOf,
    type PayState,
    type WorkerRequest,
    type WorkerRequestKind,
} from '@/api/payments.schema';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    DateField,
    EmptyState,
    Modal,
    StatCard,
    useToast,
} from '@/components/ui';
import { findAbsenceReason } from '@/features/control-panel/sections/director.utils';
import { RequestComposer } from '@/features/requests/RequestComposer';
import { KIND_TITLES, PAY_KINDS } from '@/features/requests/requestWords';
import {
    dateTime,
    dayMonth,
    hours,
    monthLabel,
    shiftMonth,
} from '@/features/control-panel/sections/payments/payments.utils';
import { money } from '@/lib/money';
import { formatFullDate, todayKyivISO } from '@/lib/date';
import { useCabinetReads } from '@/MobileAuth/cabinetReads';

/**
 * «Скільки я заробив, скільки мені винні, і як про це спитати».
 *
 * The 25.08.2026 decision kept money off the phone entirely; the owner
 * reversed it on 03.09.2026. What made the reversal safe is that nothing here
 * computes a price: every figure arrives from `GET /auth/profile/pay`, which
 * the server builds with the same function the office panel reads. A phone
 * that priced its own day would be a phone that could argue with the cash
 * drawer, and the argument would be unresolvable.
 *
 * The three buttons are asks, not transactions. Pressing «Попросити виплату»
 * moves no money and settles nothing — it puts a dated row on the office's
 * worklist, and the answer comes back onto this same screen with a name and a
 * date on it. That is the whole feature: «я ж просив» and «вам відповіли»
 * stop being two people's memories.
 *
 * No socket. The dashboard channel refuses a subscription that is not
 * management, so the cabinet learns of an answer on its next focus — which for
 * a phone in a pocket is the moment its owner looks at it.
 *
 * From home («СК-45», D7) the same screen reads `/home/pay` and draws no ask at
 * all: no buttons, no «Оскаржити день», no list of asks. Home is read-only by
 * the owner's ★, and a button there would be a refusal waiting to happen.
 */

interface WorkerPayTabProps {
    /**
     * The month on screen, as a first-of-month ISO date.
     *
     * Lifted into the Dashboard because `TabPanel` unmounts what is not
     * active: kept here, paging back to July and glancing at «Огляд» would
     * come back to September.
     */
    month: string;
    onMonthChange: (month: string) => void;
}

/** What each ask is called on screen — one dictionary with «Звернення» («ЗК-2»). */
const KIND_LABELS: Record<WorkerRequestKind, string> = KIND_TITLES;

const STATUS_LOOK: Record<
    WorkerRequest['status'],
    { label: string; tone: 'neutral' | 'success' | 'danger' }
> = {
    open: { label: 'Очікує', tone: 'neutral' },
    resolved: { label: 'Виконано', tone: 'success' },
    declined: { label: 'Відхилено', tone: 'danger' },
};

/**
 * The month's calendar as one list, in date order: the worked days and the
 * days the merge settled as «не був».
 *
 * Merged rather than shown as two sections, because the question this list
 * answers is «що в мене за цей місяць» — and an absence between two paid days
 * is precisely what explains the gap somebody is looking at.
 */
interface MonthEntry {
    date: string;
    /** null for an absence: there is no worked day behind it. */
    day: { hours: number; spec_label: string; amount: number; state: PayState } | null;
    /** The absence reason CODE; the label dictionary is director.utils'. */
    absence: string | null;
}

export function WorkerPayTab({ month, onMonthChange }: WorkerPayTabProps) {
    const toast = useToast();
    const queryClient = useQueryClient();

    /**
     * The day whose dispute modal is open, as an ISO date. `null` closes the
     * modal; `''` opens it on a day nobody has named yet.
     */
    const [disputeDay, setDisputeDay] = useState<string | null>(null);
    const [disputeText, setDisputeText] = useState('');
    /**
     * Whether the modal has to ask which day this is about.
     *
     * A dispute opened from a row already knows its day and must not offer to
     * change it — the row under the thumb is the day being argued. A dispute
     * opened from «Оскаржити інший день» has no row behind it by definition,
     * which is the whole point of that button: «мене взагалі не внесли» is a
     * complaint about a date that is missing from the list, and until now the
     * only way to file it was to find a row that was there.
     */
    const [disputeNeedsDay, setDisputeNeedsDay] = useState(false);
    /** «Інше питання про оплату» («ЗК-2», P-180 D2b): the written form, kind `pay`. */
    const [writing, setWriting] = useState(false);

    const reads = useCabinetReads();
    const asks = !reads.home;
    const pay = useQuery(reads.pay(month));

    const requests = useQuery({
        queryKey: authKeys.myRequests(),
        queryFn: () => authApi.getMyRequests(),
        enabled: asks,
    });
    // Who reads a pay question (D2a), asked only once the form is opened.
    const appeals = useQuery({
        queryKey: authKeys.myAppeals(),
        queryFn: () => authApi.getMyAppeals(),
        enabled: asks && writing,
    });

    const ask = useMutation({
        mutationFn: (payload: { kind: WorkerRequestKind; work_date?: string; message?: string }) =>
            authApi.createRequest(payload),
        onSuccess: (request) => {
            // Invariant 29: the modal closes and the field clears because the
            // server wrote the row, and the list below refreshes from the
            // server rather than from what was typed. A duplicate ask is
            // refused by name, so there is nothing optimistic to undo.
            setDisputeDay(null);
            setDisputeText('');
            void queryClient.invalidateQueries({ queryKey: authKeys.myRequests() });
            toast.success(
                request.kind === 'dispute' && request.work_date
                    ? `Оскарження дня ${formatFullDate(request.work_date)} надіслано в контору`
                    : `Запит «${KIND_LABELS[request.kind]}» надіслано в контору`,
            );
        },
        // The server's sentence, word for word. The duplicate refusal
        // («У вас вже є відкритий запит цього типу») tells a person what to do
        // next; any wording invented here would be a second, worse copy of a
        // rule that lives in the schema.
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    if (pay.isLoading) {
        return (
            <div className="flex items-center justify-center gap-2 py-10 text-ink-muted">
                <Loader2 size={16} aria-hidden="true" className="animate-spin" />
                Рахуємо дні…
            </div>
        );
    }

    if (pay.isError || !pay.data) {
        return (
            <EmptyState
                title="Не вдалося показати оплату"
                // The server's own sentence (invariant 29). The old fixed line
                // below was a guess, and the wrong guess for every refusal that
                // is not a dead network — a person reading it went looking at
                // the Wi-Fi instead of at what was actually said.
                description={pay.error?.message ?? "Немає зв'язку із сервером. Спробуйте ще раз."}
                action={
                    <Button variant="secondary" onClick={() => void pay.refetch()}>
                        Спробувати ще раз
                    </Button>
                }
            />
        );
    }

    const data = pay.data;
    const entries: MonthEntry[] = [
        ...data.days.map((day) => ({
            date: day.date,
            day: {
                hours: day.hours,
                spec_label: day.spec_label,
                amount: day.amount,
                state: payStateOf(day),
            },
            absence: null,
        })),
        ...data.absences.map((a) => ({ date: a.date, day: null, absence: a.reason })),
    ].sort((a, b) => a.date.localeCompare(b.date));

    // The pay asks only: «Помилка в програмі» and «Інше» live in «Мій профіль».
    const payAsks = (requests.data ?? []).filter((request) => PAY_KINDS.includes(request.kind));

    const openDispute = (date: string) => {
        setDisputeText('');
        setDisputeNeedsDay(false);
        setDisputeDay(date);
    };

    /** The same modal, opened with no day behind it — the worker types one. */
    const openDisputeForAnyDay = () => {
        setDisputeText('');
        setDisputeNeedsDay(true);
        setDisputeDay('');
    };

    return (
        <div className="flex flex-col gap-5 pt-5">
            {/* WHAT WAS EARNED. The three short windows slide from the real
                today rather than from the month on screen: the answer to
                «скільки я заробив сьогодні» must not change when the calendar
                is paged back. */}
            <section className="grid grid-cols-2 gap-3 md:grid-cols-4" aria-label="Заробіток">
                <StatCard label="Сьогодні" value={money(data.totals.today)} />
                <StatCard label="3 дні" value={money(data.totals.last3)} />
                <StatCard label="Тиждень" value={money(data.totals.week)} />
                <StatCard label="Місяць" value={money(data.totals.month)} />
            </section>

            {/* WHAT IS OWED. Not bounded by the month above it, and that is the
                point: money that was forgotten is by definition not in the
                month somebody happens to be looking at. */}
            {/* «БХ-5»: with no «Виплати ведуться з» the plant counts no
                debt, and the cabinet says nothing about one — not even that
                there is none. An older server (no field) draws as before. */}
            {debtCounted(data.payouts_from) && (
                <Card padding="md" surface="raised">
                    {data.debt.days === 0 ? (
                        <p className="text-sm font-semibold text-success">
                            Усі відпрацьовані дні оплачені
                        </p>
                    ) : (
                        <div className="flex flex-wrap items-center justify-between gap-3">
                            <div className="min-w-0">
                                <p className="overline">Борг заводу перед вами</p>
                                <p className="mt-1 text-sm text-ink-muted">
                                    {data.debt.days} дн. ({hours(data.debt.hours)})
                                    {data.debt.oldest && `, з ${formatFullDate(data.debt.oldest)}`}
                                </p>
                            </div>
                            <span className="shrink-0 text-3xl font-semibold tracking-tight tnum text-warning">
                                {money(data.debt.amount)}
                            </span>
                        </div>
                    )}
                </Card>
            )}

            {/* THE ASKS THAT NAME NO DAY. «Оскаржити день» sits on the day
                it is about, because a dispute that does not name its day gives
                the office nothing to check. The fourth press («ЗК-2»)
                is a question about pay in the person's own words. */}
            {asks && (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <Button
                        variant="secondary"
                        size="lg"
                        isLoading={ask.isPending && ask.variables?.kind === 'payout'}
                        onClick={() => ask.mutate({ kind: 'payout' })}
                    >
                        <Banknote size={16} aria-hidden="true" />
                        Попросити виплату
                    </Button>
                    <Button
                        variant="secondary"
                        size="lg"
                        isLoading={ask.isPending && ask.variables?.kind === 'raise'}
                        onClick={() => ask.mutate({ kind: 'raise' })}
                    >
                        <TrendingUp size={16} aria-hidden="true" />
                        Попросити підвищення
                    </Button>
                    <Button variant="secondary" size="lg" onClick={() => setWriting(true)}>
                        <MessageCircleQuestion size={16} aria-hidden="true" />
                        Інше питання про оплату
                    </Button>
                </div>
            )}

            {/* THE MONTH, DAY BY DAY */}
            <Card padding="none">
                <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-2">
                    <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => onMonthChange(shiftMonth(month, -1))}
                        aria-label="Попередній місяць"
                    >
                        <ChevronLeft size={16} aria-hidden="true" />
                    </Button>
                    <span className="font-semibold">{monthLabel(data.month)}</span>
                    <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => onMonthChange(shiftMonth(month, 1))}
                        aria-label="Наступний місяць"
                    >
                        <ChevronRight size={16} aria-hidden="true" />
                    </Button>
                </div>

                {entries.length === 0 ? (
                    <div className="p-5">
                        <EmptyState
                            title="За цей місяць днів немає"
                            description="День зʼявиться тут після того, як бригадир здасть зміну."
                        />
                    </div>
                ) : (
                    <ul className="flex flex-col">
                        {entries.map((entry) => (
                            <li
                                key={entry.date}
                                className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-line px-3 py-3 last:border-0"
                            >
                                <div className="min-w-0">
                                    <p className="font-semibold tnum text-ink">
                                        {dayMonth(entry.date)}
                                    </p>
                                    <p className="text-sm text-ink-muted">
                                        {entry.day
                                            ? `${entry.day.spec_label} · ${hours(entry.day.hours)}`
                                            : (findAbsenceReason(entry.absence)?.label ?? 'Прогул')}
                                    </p>
                                </div>
                                <div className="flex items-center gap-3">
                                    {entry.day && (
                                        <div className="text-right">
                                            <p className="font-semibold tnum text-ink">
                                                {money(entry.day.amount)}
                                            </p>
                                            {/* A word, not a tick: «оплачено»
                                                is the fact, and a green mark
                                                on its own has to be learned.
                                                «БХ-5»: a day «до обліку виплат»
                                                has no badge — no claim either way. */}
                                            {entry.day.state !== 'untracked' && (
                                                <Badge
                                                    tone={
                                                        entry.day.state === 'paid'
                                                            ? 'success'
                                                            : 'warning'
                                                    }
                                                    size="sm"
                                                >
                                                    {entry.day.state === 'paid'
                                                        ? 'Оплачено'
                                                        : 'Не оплачено'}
                                                </Badge>
                                            )}
                                        </div>
                                    )}
                                    {asks && (
                                        <Button
                                            variant="ghost"
                                            size="sm"
                                            onClick={() => openDispute(entry.date)}
                                        >
                                            Оскаржити день
                                        </Button>
                                    )}
                                </div>
                            </li>
                        ))}
                    </ul>
                )}
            </Card>

            {/* WHAT WAS ASKED, AND WHAT CAME OF IT */}
            {asks && (
                <Card padding="md">
                    <CardHeader
                        title="Мої запити"
                        subtitle="Відповідь контори приходить сюди, з іменем і датою"
                        action={
                            // The per-row «Оскаржити день» covers the days that ARE
                            // in the list. The commonest complaint is about one that
                            // is not — «мене взагалі не внесли» — and a day nobody
                            // entered has no row to press. The backend takes a
                            // dispute for any past date, so the affordance belongs
                            // here, beside the asks, rather than nowhere.
                            <Button variant="secondary" size="sm" onClick={openDisputeForAnyDay}>
                                Оскаржити інший день
                            </Button>
                        }
                    />
                    {requests.isPending ? (
                        // A fetch still in flight is not an empty list either, and
                        // this one is in flight for longer than it looks: the two
                        // queries on this tab are independent, «Оплата» renders as
                        // soon as the pay half answers, and the asks have their own
                        // rate limit — so a 429 on this one alone runs the default
                        // three retries with their backoff. For those seconds a
                        // person with two open asks was being told they had never
                        // asked for anything.
                        <div className="flex items-center gap-2 py-4 text-ink-muted">
                            <Loader2 size={16} aria-hidden="true" className="animate-spin" />
                            Завантажуємо ваші запити…
                        </div>
                    ) : requests.isError ? (
                        // Invariant 29: a fetch that failed is not an empty list.
                        // The old branch drew «Ви ще нічого не просили» over a dead
                        // request, telling somebody who had asked twice that they
                        // had never asked at all.
                        <div className="flex flex-col items-start gap-3">
                            <p className="text-sm font-semibold text-danger">
                                {requests.error.message}
                            </p>
                            <Button
                                variant="secondary"
                                size="sm"
                                onClick={() => void requests.refetch()}
                            >
                                Спробувати ще раз
                            </Button>
                        </div>
                    ) : payAsks.length > 0 ? (
                        <ul className="flex flex-col gap-3">
                            {payAsks.map((request) => (
                                <li
                                    key={request.id}
                                    className="flex flex-col gap-1 border-b border-line pb-3 last:border-0 last:pb-0"
                                >
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                        <span className="font-semibold text-ink">
                                            {KIND_LABELS[request.kind]}
                                            {request.work_date &&
                                                ` — ${formatFullDate(request.work_date)}`}
                                        </span>
                                        <Badge tone={STATUS_LOOK[request.status].tone} size="sm">
                                            {STATUS_LOOK[request.status].label}
                                        </Badge>
                                    </div>
                                    <span className="text-xs text-ink-subtle tnum">
                                        Надіслано {dateTime(request.created_at)}
                                    </span>
                                    {request.message && (
                                        <p className="text-sm text-ink-muted">
                                            «{request.message}»
                                        </p>
                                    )}
                                    {request.status !== 'open' && (
                                        <p className="text-sm text-ink-muted">
                                            {request.resolution_comment && (
                                                <span className="text-ink">
                                                    {request.resolution_comment}{' '}
                                                </span>
                                            )}
                                            <span className="text-xs text-ink-subtle">
                                                {request.resolved_by_name}
                                                {request.resolved_at &&
                                                    `, ${dateTime(request.resolved_at)}`}
                                            </span>
                                        </p>
                                    )}
                                </li>
                            ))}
                        </ul>
                    ) : (
                        <p className="text-sm text-ink-muted">
                            Ви ще нічого не просили. Кнопки вище надсилають запит у контору.
                        </p>
                    )}
                </Card>
            )}

            <Modal
                isOpen={asks && disputeDay !== null}
                onClose={() => setDisputeDay(null)}
                title="Оскарження дня"
                description={disputeDay ? formatFullDate(disputeDay) : undefined}
                size="sm"
                placement="bottom"
                footer={
                    <Button
                        size="lg"
                        className="w-full"
                        // The day is as required as the words: a dispute with
                        // no date gives the office nothing to look up, and the
                        // server refuses one for the same reason.
                        disabled={disputeText.trim() === '' || !disputeDay}
                        isLoading={ask.isPending && ask.variables?.kind === 'dispute'}
                        onClick={() =>
                            disputeDay &&
                            ask.mutate({
                                kind: 'dispute',
                                work_date: disputeDay,
                                message: disputeText.trim(),
                            })
                        }
                    >
                        Надіслати оскарження
                    </Button>
                }
            >
                {/* Only when no row named the day. Opened from a row, the date
                    is the row under the thumb and offering to change it would
                    turn one gesture into two questions. `max` is today in Kyiv,
                    not on the handset — see `todayKyivISO`; the server refuses
                    a day that has not happened, and a picker offering one
                    invites the refusal. */}
                {disputeNeedsDay && (
                    <div className="mb-4">
                        <DateField
                            label="Який день ви оскаржуєте?"
                            labelClassName="text-sm font-semibold text-ink"
                            aria-label="Який день ви оскаржуєте"
                            value={disputeDay}
                            max={todayKyivISO()}
                            onChange={(iso) => setDisputeDay(iso ?? '')}
                        />
                    </div>
                )}

                {/* Required, and the button says so by being disabled rather
                    than by a refusal after the fact: a bare «день не той»
                    gives the office nothing to check, which is why the server
                    refuses it too. */}
                <label className="flex flex-col gap-2">
                    <span className="text-sm font-semibold text-ink">Що не так із цим днем?</span>
                    <textarea
                        aria-label="Що не так із цим днем"
                        className="h-[110px] w-full resize-none rounded-md border border-line bg-surface-raised p-3 text-base text-ink outline-none focus:border-accent"
                        placeholder="Наприклад: я був на роботі, а день стоїть як прогул"
                        maxLength={500}
                        value={disputeText}
                        onChange={(e) => setDisputeText(e.target.value)}
                    />
                </label>
            </Modal>

            <Modal
                isOpen={asks && writing}
                onClose={() => setWriting(false)}
                title="Інше питання про оплату"
                size="md"
                placement="bottom"
            >
                <RequestComposer
                    topics={['pay']}
                    initialKind="pay"
                    readers={appeals.data?.readers}
                    onBack={() => setWriting(false)}
                    backLabel="До оплати"
                    page={window.location.pathname}
                    onChanged={() => {
                        void queryClient.invalidateQueries({ queryKey: authKeys.myRequests() });
                        void queryClient.invalidateQueries({ queryKey: authKeys.myAppeals() });
                    }}
                />
            </Modal>
        </div>
    );
}
