import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Banknote, ChevronLeft, ChevronRight, Loader2 } from 'lucide-react';

import { directorApi, type PayDay } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Badge, Button, Card, EmptyState, Input, useConfirm, useToast } from '@/components/ui';
import { REASON_LABELS, findAbsenceReason } from '@/features/control-panel/sections/director.utils';
import PayDayModal from '@/features/control-panel/sections/payments/PayDayModal';
import {
    WEEKDAY_LABELS,
    dayMonth,
    hours,
    monthLabel,
    monthStart,
    monthWeeks,
    shiftMonth,
} from '@/features/control-panel/sections/payments/payments.utils';
import { money, ratePair } from '@/lib/money';
import { formatFullDate, todayLocalISO } from '@/lib/date';

interface WorkerPaymentsPanelProps {
    workerId: number;
    /** Whether this viewer may actually settle days, or only read them. */
    canPay: boolean;
    /** `override_attendance` — whether a day opens for correction from here. */
    canOverride: boolean;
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
 *
 * The selection (batch «Г4») rides on top without changing the default: nothing
 * ticked means «Оплатити зараз» pays everything owed, exactly as before, and a
 * ticked subset narrows the same confirmed payment to the days named — the
 * owner's «оплатити 14-те і 24-те окремо».
 */
export default function WorkerPaymentsPanel({
    workerId,
    canPay,
    canOverride,
}: WorkerPaymentsPanelProps) {
    const [month, setMonth] = useState<string>(monthStart(todayLocalISO()));
    const [showTally, setShowTally] = useState(false);
    // ISO dates ticked for a partial payment. Kept as a set of dates rather
    // than of list positions: the unpaid list is refetched under the ticks,
    // and a date either is still owed or silently drops out of the selection.
    const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
    // The «з…по…» pair for adding a stretch of days in one move.
    const [rangeFrom, setRangeFrom] = useState('');
    const [rangeTo, setRangeTo] = useState('');
    /** The calendar cell opened for correction, as an ISO date. */
    const [editingDate, setEditingDate] = useState<string | null>(null);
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
            // Only on success (invariant 29): a refused payment leaves the
            // ticks standing, because the days are still owed.
            setSelected(new Set());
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
    const byAbsence = new Map<string, string>(data.absences.map((a) => [a.date, a.reason]));

    // The ticks intersected with what is owed RIGHT NOW: a day somebody else
    // settled between the tick and the click simply falls out, and what the
    // button offers is always payable in full.
    const selectedDays = data.unpaid.filter((day) => selected.has(day.date));
    const selectedAmount = selectedDays.reduce((sum, day) => sum + day.amount, 0);
    // The days the «з…по…» pair would add, counted live so the button can say
    // what it will actually do - and be disabled when that is nothing.
    const rangeDays =
        rangeFrom && rangeTo && rangeFrom <= rangeTo
            ? data.unpaid.filter((day) => day.date >= rangeFrom && day.date <= rangeTo)
            : [];

    const toggleSelected = (date: string) => {
        setSelected((prev) => {
            const next = new Set(prev);
            if (next.has(date)) next.delete(date);
            else next.add(date);
            return next;
        });
    };

    const settle = async () => {
        // A subset when days are ticked; the whole debt when none are.
        const paying = selectedDays.length > 0 ? selectedDays : data.unpaid;
        const dates = paying.map((day) => day.date);
        if (dates.length === 0) return;
        const ok = await confirm({
            title: `Оплатити ${dates.length} дн.?`,
            message: (
                <span>
                    {data.worker.full_name}, з {formatFullDate(dates[0] ?? '')} по{' '}
                    {formatFullDate(dates[dates.length - 1] ?? '')}
                    {selectedDays.length > 0 && ' (лише обрані дні)'}. Ставки{' '}
                    {ratePair(effectiveHigh, effectiveLow)}. Суму порахує сервер за посадою кожного
                    дня.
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
                                const reason = cell.iso ? byAbsence.get(cell.iso) : undefined;
                                // Four states and four looks, because the
                                // question is which of them a day is: paid,
                                // worked-and-owed, settled as absent, or not
                                // a working day at all.
                                let look = 'border-line bg-surface text-ink-muted';
                                if (day?.paid)
                                    look = 'border-success/30 bg-success/15 text-success';
                                else if (day) look = 'border-warning/40 bg-warning/15 text-warning';
                                else if (reason) look = 'border-line bg-surface text-ink-subtle';
                                if (cell.iso && selected.has(cell.iso))
                                    look += ' ring-2 ring-accent';

                                const body = cell.day !== null && (
                                    <>
                                        <div className="text-xs font-semibold">{cell.day}</div>
                                        {day && (
                                            <div className="text-[11px] leading-tight">
                                                <div>{day.hours}</div>
                                                <div className="font-semibold">
                                                    {Math.round(day.amount)}
                                                </div>
                                            </div>
                                        )}
                                        {!day && reason && (
                                            <span
                                                aria-hidden="true"
                                                className={`mx-auto mt-1 block h-2 w-2 rounded-full ${
                                                    findAbsenceReason(reason)?.dot ?? 'bg-danger'
                                                }`}
                                            />
                                        )}
                                    </>
                                );

                                // A cell opens for correction when the viewer
                                // may correct days at all, or to read a
                                // receipt when the day is settled. Otherwise
                                // it is a reading, not a control.
                                const opens =
                                    cell.iso !== null && (canOverride || day?.paid === true);
                                const classes = `min-h-[54px] rounded-md border px-1 py-1 text-center ${
                                    cell.iso ? look : 'border-transparent'
                                }`;

                                if (opens && cell.iso) {
                                    const iso = cell.iso;
                                    return (
                                        <button
                                            key={iso}
                                            type="button"
                                            className={classes}
                                            title={reason ? REASON_LABELS[reason] : undefined}
                                            aria-label={`Відкрити день ${formatFullDate(iso)}`}
                                            onClick={() => setEditingDate(iso)}
                                        >
                                            {body}
                                        </button>
                                    );
                                }
                                return (
                                    <div
                                        key={cell.iso ?? `pad-${index}`}
                                        className={classes}
                                        title={reason ? REASON_LABELS[reason] : undefined}
                                    >
                                        {body}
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
                                    {selectedDays.length > 0
                                        ? `Оплатити вибрані: ${selectedDays.length} дн. — ${money(selectedAmount)}`
                                        : 'Оплатити зараз'}
                                </Button>
                            )}
                        </div>
                        {showTally && (
                            <div className="flex flex-col gap-2 border-t border-line pt-2">
                                {canPay && (
                                    <div className="flex flex-wrap items-end gap-2">
                                        <Button
                                            variant="ghost"
                                            size="sm"
                                            onClick={() =>
                                                setSelected(
                                                    new Set(data.unpaid.map((day) => day.date)),
                                                )
                                            }
                                        >
                                            Обрати всі
                                        </Button>
                                        <Button
                                            variant="ghost"
                                            size="sm"
                                            disabled={selectedDays.length === 0}
                                            onClick={() => setSelected(new Set())}
                                        >
                                            Очистити
                                        </Button>
                                        <Input
                                            label="З дати"
                                            inputSize="sm"
                                            type="date"
                                            value={rangeFrom}
                                            onChange={(e) => setRangeFrom(e.target.value)}
                                        />
                                        <Input
                                            label="По дату"
                                            inputSize="sm"
                                            type="date"
                                            value={rangeTo}
                                            onChange={(e) => setRangeTo(e.target.value)}
                                        />
                                        <Button
                                            variant="secondary"
                                            size="sm"
                                            disabled={rangeDays.length === 0}
                                            onClick={() =>
                                                setSelected((prev) => {
                                                    const next = new Set(prev);
                                                    for (const day of rangeDays) next.add(day.date);
                                                    return next;
                                                })
                                            }
                                        >
                                            Додати період
                                            {rangeDays.length > 0 && ` (${rangeDays.length} дн.)`}
                                        </Button>
                                    </div>
                                )}
                                <div className="flex flex-col gap-1">
                                    {data.unpaid.map((day) =>
                                        canPay ? (
                                            <label
                                                key={day.date}
                                                className="flex cursor-pointer items-center justify-between gap-2 text-sm"
                                            >
                                                <span className="flex min-w-0 items-center gap-2">
                                                    <input
                                                        type="checkbox"
                                                        className="accent-accent"
                                                        checked={selected.has(day.date)}
                                                        onChange={() => toggleSelected(day.date)}
                                                    />
                                                    <span className="truncate text-ink-muted">
                                                        {dayMonth(day.date)} · {day.spec_label} ·{' '}
                                                        {hours(day.hours)}
                                                    </span>
                                                </span>
                                                <span className="font-semibold">
                                                    {money(day.amount)}
                                                </span>
                                            </label>
                                        ) : (
                                            <div
                                                key={day.date}
                                                className="flex items-center justify-between gap-2 text-sm"
                                            >
                                                <span className="text-ink-muted">
                                                    {dayMonth(day.date)} · {day.spec_label} ·{' '}
                                                    {hours(day.hours)}
                                                </span>
                                                <span className="font-semibold">
                                                    {money(day.amount)}
                                                </span>
                                            </div>
                                        ),
                                    )}
                                </div>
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

            {/* ONE DAY, OPENED */}
            {editingDate && (
                <PayDayModal
                    workerId={workerId}
                    workerName={data.worker.full_name}
                    date={editingDate}
                    day={byDate.get(editingDate)}
                    absenceReason={byAbsence.get(editingDate)}
                    canOverride={canOverride}
                    canPay={canPay}
                    onClose={() => setEditingDate(null)}
                />
            )}
        </div>
    );
}
