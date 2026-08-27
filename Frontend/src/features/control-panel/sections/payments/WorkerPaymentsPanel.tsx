import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Banknote, ChevronLeft, ChevronRight, Loader2 } from 'lucide-react';

import { directorApi, type PayDay } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Badge, Button, Card, EmptyState, Input, useConfirm, useToast } from '@/components/ui';
import {
    WEEKDAY_LABELS,
    dayMonth,
    hours,
    money,
    monthLabel,
    monthStart,
    monthWeeks,
    shiftMonth,
} from '@/features/control-panel/sections/payments/payments.utils';
import { formatFullDate, todayLocalISO } from '@/lib/date';

interface WorkerPaymentsPanelProps {
    workerId: number;
    /** Whether this viewer may actually settle days, or only read them. */
    canPay: boolean;
}

/**
 * The rate to pay by: what was typed, or the suggestion when nothing usable was.
 *
 * A cleared field is not "nothing an hour" - it is a person part-way through
 * retyping a number, and the server refuses a zero anyway. So an empty or
 * nonsensical field falls back to the figure the last payroll run used, which
 * is what the field was showing before it was touched.
 */
function usableRate(typed: string | null, suggested: number): number {
    if (typed === null || typed.trim() === '') return suggested;
    const value = Number(typed);
    return Number.isFinite(value) && value > 0 ? value : suggested;
}

/**
 * One person's money: which days are settled, which are not, and paying them.
 *
 * The same component in two places — a tab of the dossier and a dialog opened
 * from the payments grid — because they are the same question asked from two
 * directions, and the owner's «в досьє натиснути оплатити зараз» is the one
 * that has to work from anywhere.
 *
 * Three things about it are deliberate:
 *
 * - **The calendar shows a month; the debt does not.** An unpaid fortnight
 *   from March is invisible in a September calendar, and it is exactly what
 *   somebody opening this screen is looking for. The month is for reading; the
 *   debt line underneath is the answer.
 * - **Nothing here computes a price.** Every amount arrives from the server,
 *   which reprices each day from the attendance at the confirmed rates. The
 *   total under the day list is a sum of figures the server sent, so a stale
 *   screen shows a stale total rather than an invented one.
 * - **The rates are shown before they are used, not after.** They are
 *   prefilled from the last payroll run and editable, because the modal that
 *   prints the workbook has always let them be typed and the cash has to match
 *   the sheet.
 */
export default function WorkerPaymentsPanel({ workerId, canPay }: WorkerPaymentsPanelProps) {
    const [month, setMonth] = useState<string>(monthStart(todayLocalISO()));
    const [showTally, setShowTally] = useState(false);
    // null until the field is touched, and an empty string once it is. The
    // two are not the same: a field that re-shows the suggestion the moment it
    // is cleared turns typing 200 into 180200.
    const [rateHigh, setRateHigh] = useState<string | null>(null);
    const [rateLow, setRateLow] = useState<string | null>(null);
    const confirm = useConfirm();
    const toast = useToast();
    const queryClient = useQueryClient();

    const query = useQuery({
        queryKey: directorKeys.workerPayments(workerId, month),
        queryFn: () => directorApi.getWorkerPayments(workerId, month),
    });

    // Above the early returns, because the mutation below pays at exactly the
    // rates the screen is showing - reading them twice is how the two drift.
    const effectiveHigh = usableRate(rateHigh, query.data?.rates.rate_high ?? 0);
    const effectiveLow = usableRate(rateLow, query.data?.rates.rate_low ?? 0);

    const pay = useMutation({
        mutationFn: (dates: string[]) =>
            directorApi.payWorkerDays(workerId, dates, effectiveHigh, effectiveLow),
        onSuccess: (result) => {
            toast.success(
                `Оплачено ${result.days} дн. за ${result.period} — ${money(result.total_amount)}`,
            );
        },
        onError: (error: Error) => toast.error(error.message),
        // On failure too: a 409 means somebody else already settled these days,
        // and the list on screen is the thing that is wrong (invariant 29).
        onSettled: () => {
            void queryClient.invalidateQueries({ queryKey: directorKeys.allPayments });
        },
    });

    if (query.isLoading) {
        return (
            <div className="flex items-center justify-center gap-2 py-10 text-ink-muted">
                <Loader2 size={16} aria-hidden="true" className="animate-spin" />
                Рахуємо дні…
            </div>
        );
    }

    if (query.isError || !query.data) {
        return (
            <EmptyState
                title="Не вдалося порахувати оплати"
                description="Немає зв'язку із сервером. Спробуйте ще раз."
                action={
                    <Button variant="secondary" onClick={() => void query.refetch()}>
                        Спробувати ще раз
                    </Button>
                }
            />
        );
    }

    const data = query.data;
    const byDate = new Map<string, PayDay>(data.days.map((day) => [day.date, day]));

    const settle = async () => {
        const dates = data.unpaid.map((day) => day.date);
        if (dates.length === 0) return;
        const ok = await confirm({
            title: `Оплатити ${dates.length} дн.?`,
            message: (
                <span>
                    {data.worker.full_name}, з {formatFullDate(dates[0] ?? '')} по{' '}
                    {formatFullDate(dates[dates.length - 1] ?? '')}. Ставки {effectiveHigh} /{' '}
                    {effectiveLow} ₴ за годину. Суму порахує сервер за посадою кожного дня.
                </span>
            ),
            confirmLabel: 'Оплатити',
        });
        if (ok) pay.mutate(dates);
    };

    return (
        <div className="flex flex-col gap-4">
            {/* MONTH */}
            <div className="flex items-center justify-between gap-2">
                <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setMonth(shiftMonth(month, -1))}
                    aria-label="Попередній місяць"
                >
                    <ChevronLeft size={16} aria-hidden="true" />
                </Button>
                <span className="font-semibold">{monthLabel(data.month)}</span>
                <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setMonth(shiftMonth(month, 1))}
                    aria-label="Наступний місяць"
                >
                    <ChevronRight size={16} aria-hidden="true" />
                </Button>
            </div>

            {/* CALENDAR */}
            <div>
                <div className="mb-1 grid grid-cols-7 gap-1">
                    {WEEKDAY_LABELS.map((label) => (
                        <div key={label} className="text-center text-xs text-ink-muted">
                            {label}
                        </div>
                    ))}
                </div>
                <div className="flex flex-col gap-1">
                    {monthWeeks(data.month).map((week) => (
                        <div
                            key={week.map((c) => c.iso ?? '-').join()}
                            className="grid grid-cols-7 gap-1"
                        >
                            {week.map((cell, index) => {
                                const day = cell.iso ? byDate.get(cell.iso) : undefined;
                                // Three states and three looks, because the
                                // question is which of the three a day is:
                                // paid, worked-and-owed, or not a working day.
                                let look = 'border-line bg-surface text-ink-muted';
                                if (day?.paid)
                                    look = 'border-success/30 bg-success/15 text-success';
                                else if (day) look = 'border-warning/40 bg-warning/15 text-warning';

                                return (
                                    <div
                                        key={cell.iso ?? `pad-${index}`}
                                        className={`min-h-[54px] rounded-md border px-1 py-1 text-center ${
                                            cell.iso ? look : 'border-transparent'
                                        }`}
                                    >
                                        {cell.day !== null && (
                                            <>
                                                <div className="text-xs font-semibold">
                                                    {cell.day}
                                                </div>
                                                {day && (
                                                    <div className="text-[11px] leading-tight">
                                                        <div>{day.hours}</div>
                                                        <div className="font-semibold">
                                                            {Math.round(day.amount)}
                                                        </div>
                                                    </div>
                                                )}
                                            </>
                                        )}
                                    </div>
                                );
                            })}
                        </div>
                    ))}
                </div>
            </div>

            {/* THE DEBT */}
            <Card padding="sm" surface="raised">
                {data.debt.days === 0 ? (
                    <div className="text-sm font-semibold text-success">
                        Усі відпрацьовані дні оплачені
                    </div>
                ) : (
                    <div className="flex flex-col gap-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-sm">
                                Не оплачено <b>{data.debt.days}</b> дн. ({hours(data.debt.hours)})
                                {data.debt.oldest && `, з ${formatFullDate(data.debt.oldest)}`}
                            </span>
                            <Badge tone="warning">{money(data.debt.amount)}</Badge>
                        </div>
                        <div className="flex flex-wrap gap-2">
                            <Button
                                variant="secondary"
                                size="sm"
                                onClick={() => setShowTally((open) => !open)}
                            >
                                {showTally ? 'Згорнути розрахунок' : 'Розрахувати зараз'}
                            </Button>
                            {canPay && (
                                <Button
                                    variant="success"
                                    size="sm"
                                    onClick={() => void settle()}
                                    isLoading={pay.isPending}
                                >
                                    <Banknote size={16} aria-hidden="true" />
                                    Оплатити зараз
                                </Button>
                            )}
                        </div>
                        {showTally && (
                            <div className="flex flex-col gap-1 border-t border-line pt-2">
                                {data.unpaid.map((day) => (
                                    <div
                                        key={day.date}
                                        className="flex items-center justify-between gap-2 text-sm"
                                    >
                                        <span className="text-ink-muted">
                                            {dayMonth(day.date)} · {day.spec_label} ·{' '}
                                            {hours(day.hours)}
                                        </span>
                                        <span className="font-semibold">{money(day.amount)}</span>
                                    </div>
                                ))}
                            </div>
                        )}
                    </div>
                )}
            </Card>

            {/* THE RATES */}
            {canPay && data.debt.days > 0 && (
                <div className="grid grid-cols-2 gap-3">
                    <Input
                        label="Висока ставка"
                        inputSize="sm"
                        type="number"
                        min={1}
                        value={rateHigh ?? String(data.rates.rate_high)}
                        onChange={(e) => setRateHigh(e.target.value)}
                        // Named, because the pair is not a preference: it is
                        // what the plant last actually paid by.
                        hint={data.rates.source ? `З: ${data.rates.source}` : 'Ще не рахували ЗП'}
                    />
                    <Input
                        label="Звичайна ставка"
                        inputSize="sm"
                        type="number"
                        min={1}
                        value={rateLow ?? String(data.rates.rate_low)}
                        onChange={(e) => setRateLow(e.target.value)}
                    />
                </div>
            )}
        </div>
    );
}
