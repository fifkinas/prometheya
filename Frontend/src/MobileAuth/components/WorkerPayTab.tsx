import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Banknote, ChevronLeft, ChevronRight, Loader2, TrendingUp } from 'lucide-react';

import { authApi } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';
import type { WorkerRequest, WorkerRequestKind } from '@/api/payments.schema';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    EmptyState,
    Modal,
    StatCard,
    useToast,
} from '@/components/ui';
import { findAbsenceReason } from '@/features/control-panel/sections/director.utils';
import {
    dateTime,
    dayMonth,
    hours,
    money,
    monthLabel,
    shiftMonth,
} from '@/features/control-panel/sections/payments/payments.utils';
import { formatFullDate } from '@/lib/date';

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

/** What each ask is called on screen. The server has its own copy for Telegram. */
const KIND_LABELS: Record<WorkerRequestKind, string> = {
    payout: 'Виплата',
    raise: 'Підвищення ставки',
    dispute: 'Оскарження дня',
};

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
    day: { hours: number; spec_label: string; amount: number; paid: boolean } | null;
    /** The absence reason CODE; the label dictionary is director.utils'. */
    absence: string | null;
}

export function WorkerPayTab({ month, onMonthChange }: WorkerPayTabProps) {
    const toast = useToast();
    const queryClient = useQueryClient();

    /** The day whose dispute modal is open, as an ISO date. */
    const [disputeDay, setDisputeDay] = useState<string | null>(null);
    const [disputeText, setDisputeText] = useState('');

    const pay = useQuery({
        queryKey: authKeys.myPay(month),
        queryFn: () => authApi.getMyPay(month),
    });

    const requests = useQuery({
        queryKey: authKeys.myRequests(),
        queryFn: () => authApi.getMyRequests(),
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
                description="Немає зв'язку із сервером. Спробуйте ще раз."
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
                paid: day.paid,
            },
            absence: null,
        })),
        ...data.absences.map((a) => ({ date: a.date, day: null, absence: a.reason })),
    ].sort((a, b) => a.date.localeCompare(b.date));

    const openDispute = (date: string) => {
        setDisputeText('');
        setDisputeDay(date);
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

            {/* THE TWO ASKS THAT NAME NO DAY. A third — «Оскаржити день» —
                sits on the day it is about, because a dispute that does not
                name its day gives the office nothing to check. */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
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
            </div>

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
                                                on its own has to be learned. */}
                                            <Badge
                                                tone={entry.day.paid ? 'success' : 'warning'}
                                                size="sm"
                                            >
                                                {entry.day.paid ? 'Оплачено' : 'Не оплачено'}
                                            </Badge>
                                        </div>
                                    )}
                                    <Button
                                        variant="ghost"
                                        size="sm"
                                        onClick={() => openDispute(entry.date)}
                                    >
                                        Оскаржити день
                                    </Button>
                                </div>
                            </li>
                        ))}
                    </ul>
                )}
            </Card>

            {/* WHAT WAS ASKED, AND WHAT CAME OF IT */}
            <Card padding="md">
                <CardHeader
                    title="Мої запити"
                    subtitle="Відповідь контори приходить сюди, з іменем і датою"
                />
                {requests.data && requests.data.length > 0 ? (
                    <ul className="flex flex-col gap-3">
                        {requests.data.map((request) => (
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
                                    <p className="text-sm text-ink-muted">«{request.message}»</p>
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

            <Modal
                isOpen={disputeDay !== null}
                onClose={() => setDisputeDay(null)}
                title="Оскарження дня"
                description={disputeDay ? formatFullDate(disputeDay) : undefined}
                size="sm"
                placement="bottom"
                footer={
                    <Button
                        size="lg"
                        className="w-full"
                        disabled={disputeText.trim() === ''}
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
        </div>
    );
}
