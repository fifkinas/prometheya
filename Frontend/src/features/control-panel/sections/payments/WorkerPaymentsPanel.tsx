import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Banknote, Check, ChevronLeft, ChevronRight, Loader2, Pencil } from 'lucide-react';

import { directorApi, type PayDay } from '@/api/director.api';
import { debtCounted, payStateOf } from '@/api/payments.schema';
import { directorKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    Collapsible,
    DateField,
    EmptyState,
    Input,
    useConfirm,
    useToast,
} from '@/components/ui';
import { REASON_LABELS, findAbsenceReason } from '@/features/control-panel/sections/director.utils';
import PayDayModal from '@/features/control-panel/sections/payments/PayDayModal';
import PersonPayRate from '@/features/control-panel/sections/payments/PersonPayRate';
import PremiumPerson from '@/features/control-panel/sections/payments/PremiumPerson';
import {
    RATES_LOCKED_REASON,
    WEEKDAY_LABELS,
    dayMonth,
    daysPhrase,
    hours,
    monthLabel,
    monthStart,
    monthWeeks,
    shiftMonth,
    weekdayDate,
} from '@/features/control-panel/sections/payments/payments.utils';
import { money, PER_HOUR, perHour } from '@/lib/money';
import { formatFullDate, todayLocalISO } from '@/lib/date';

interface WorkerPaymentsPanelProps {
    workerId: number;
    /** Whether this viewer may actually settle days, or only read them. */
    canPay: boolean;
    /** `override_attendance` — whether a day opens for correction from here. */
    canOverride: boolean;
    /**
     * `manage_pay_rates` («БХ-2a») — whether the «Ставка» block writes and
     * whether «Інша сума для цих днів» may be typed (a typed amount re-prices
     * the days, which is a rate change). Without it both are drawn disabled
     * with the reason; paying at the list's rates stays.
     */
    canManageRates: boolean;
    /**
     * «Р-27m»: the panel's day on a person's card — the calendar opens on its
     * month with the day marked. Without it, this month and no mark.
     */
    day?: string | undefined;
}

/** One line of the pay panel: the days of one rate in the selection («Щ»). */
interface RateLine {
    label: string;
    amount: number;
    hours: number;
    total: number;
}

/**
 * The selection grouped by the rate each day is priced at, as the server sent
 * it. A sum of figures the server sent — the panel's own rule — so nothing
 * here prices a day; a day the server sent without a rate is left out of the
 * lines and still counted in the total by its amount.
 */
function rateLines(days: PayDay[]): RateLine[] {
    const lines = new Map<string, RateLine>();
    for (const day of days) {
        if (!day.rate) continue;
        const key = `${day.rate.label}|${day.rate.amount}`;
        const line = lines.get(key) ?? {
            label: day.rate.label,
            amount: day.rate.amount,
            hours: 0,
            total: 0,
        };
        line.hours += day.hours;
        line.total += day.amount;
        lines.set(key, line);
    }
    return [...lines.values()];
}

/** «8 год × 180 ₴ (Висока)» — what one day's hours cost, as the server priced it. */
function dayRate(day: PayDay): string {
    if (!day.rate) return hours(day.hours);
    return `${hours(day.hours)} × ${perHour(day.rate.amount)} (${day.rate.label})`;
}

/**
 * «9 год × 150 ₴ = 1 350 ₴» («Р-27y» D1): the pressed day's hours, its rate and
 * its sum, as the server priced it; a day without a rate says hours and sum.
 */
function focusLine(day: PayDay): string {
    if (!day.rate) return `${hours(day.hours)} · ${money(day.amount)}`;
    return `${hours(day.hours)} × ${money(day.rate.amount)} = ${money(day.amount)}`;
}

/**
 * A day's sum inside its calendar cell. On a 375 px phone the cell is ≈ 32 px
 * of text and «1 620 ₴» needs 39 (the browser look, 17.10.2026): below `sm`
 * the sign takes its own line under the figures. `money()` still writes the
 * sum — it is only cut at its last hard space, the one before the sign.
 */
function CellSum({ amount }: { amount: number }) {
    const sum = money(amount);
    const cut = sum.lastIndexOf(' ');
    if (cut < 0) return <div className="font-semibold tabular-nums">{sum}</div>;
    return (
        <div className="font-semibold tabular-nums" data-testid="cell-sum">
            {sum.slice(0, cut)}
            <span className="block sm:ml-0.5 sm:inline">{sum.slice(cut + 1)}</span>
        </div>
    );
}

const OVERRIDE_INVALID =
    'Введіть суму більшу за нуль (не більше двох знаків після коми) або залиште поле порожнім';

/**
 * What the one-off field holds: empty (each day at its own rate), a price, or
 * something that is neither — never silently read as empty, because a typo
 * that pays at the list is a payment nobody chose.
 */
type Override = { kind: 'empty' } | { kind: 'amount'; value: number } | { kind: 'invalid' };

function readOverride(typed: string): Override {
    const text = typed.trim();
    if (text === '') return { kind: 'empty' };
    // Digits, then at most two after a comma or a dot — the server's own rule.
    if (!/^\d+([.,]\d{1,2})?$/.test(text)) return { kind: 'invalid' };
    const value = Number(text.replace(',', '.'));
    return value > 0 ? { kind: 'amount', value } : { kind: 'invalid' };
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
 *   which prices each day at the rate in force that day («Щ»). The lines
 *   above «Оплатити зараз» — one per rate in the selection — and the total
 *   are sums of figures the server sent, so a stale screen shows a stale total
 *   rather than an invented one.
 * - **Nothing is typed by default.** A person whose days carry two rates is
 *   shown, not asked. The one field, «Інша сума для цих днів», is the owner's
 *   one-off amount (his answer (B), 16.10.2026): filled, every selected day is
 *   priced at it on the server and frozen «вручну»; its preview line is the
 *   only arithmetic here, and it says «сервер перерахує».
 *
 * The selection is the payment («Щ-7», P-162): a press on an owed day of the
 * calendar ticks it, a mouse or pen drag sweeps a run, Shift + press extends
 * from the last pressed day, and the tick list under the calendar is the same
 * selection as rows with their amounts. The bar under the calendar names the
 * days and the sum and pays exactly them; nothing picked, nothing to pay —
 * «Обрати всі» is the whole debt. A finger only taps: a calendar that
 * swallowed the finger would stop a phone from scrolling, so the range on a
 * phone is the «З дати» / «По дату» pair.
 */
export default function WorkerPaymentsPanel({
    workerId,
    canPay: viewerMayPay,
    canOverride: viewerMayOverride,
    canManageRates,
    day: shownDay,
}: WorkerPaymentsPanelProps) {
    const [month, setMonth] = useState<string>(monthStart(shownDay ?? todayLocalISO()));
    // A new panel day opens its own month again; the arrows still page freely.
    const [monthFor, setMonthFor] = useState(shownDay);
    if (shownDay !== monthFor) {
        setMonthFor(shownDay);
        setMonth(monthStart(shownDay ?? todayLocalISO()));
    }
    const [showTally, setShowTally] = useState(false);
    // ISO dates ticked for a partial payment. Kept as a set of dates rather
    // than of list positions: the unpaid list is refetched under the ticks,
    // and a date either is still owed or silently drops out of the selection.
    const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
    // The «з…по…» pair for adding a stretch of days in one move.
    const [rangeFrom, setRangeFrom] = useState('');
    const [rangeTo, setRangeTo] = useState('');
    /**
     * The day opened in its window, as an ISO date; `form` when it was opened
     * to change the hours («Змінити години», a row's «Змінити»), so a paid day
     * shows its form at once instead of behind its receipt.
     */
    const [opened, setOpened] = useState<{ date: string; form: boolean } | null>(null);
    // «Р-27y» (P-228 D1): the last day pressed on the calendar. Its line under
    // the calendar says the day's hours and money and offers «Змінити години»;
    // it follows the press, also when the press took the tick away.
    const [focusDate, setFocusDate] = useState<string | null>(null);
    // «Інша сума для цих днів, ₴/год»: empty — each day at its own rate.
    const [override, setOverride] = useState('');
    const confirm = useConfirm();
    const toast = useToast();
    const queryClient = useQueryClient();
    // «Щ-7» D2: a mouse or pen press-and-drag in flight — every owed day the
    // pointer crosses takes the state the first one got. Null when no drag.
    const sweep = useRef<{ on: boolean } | null>(null);
    // The last owed day pressed on the calendar, where Shift + press extends from.
    const anchor = useRef<string | null>(null);
    // The day a mouse or pen press already toggled, so the click that follows
    // the same press does not toggle it back.
    const pressed = useRef<string | null>(null);

    useEffect(() => {
        // Released anywhere — over another cell, outside the calendar, or
        // taken by the browser — the drag is over.
        const end = () => {
            sweep.current = null;
        };
        window.addEventListener('pointerup', end);
        window.addEventListener('pointercancel', end);
        return () => {
            window.removeEventListener('pointerup', end);
            window.removeEventListener('pointercancel', end);
        };
    }, []);

    const query = useQuery({
        queryKey: directorKeys.workerPayments(workerId, month),
        queryFn: () => directorApi.getWorkerPayments(workerId, month),
    });

    // Above the early returns: the mutation pays at exactly the amount the
    // field is showing — reading it twice is how the two drift.
    const overrideField = readOverride(override);
    const typedOverride = overrideField.kind === 'amount' ? overrideField.value : null;
    const overrideInvalid = overrideField.kind === 'invalid';

    const pay = useMutation({
        mutationFn: (dates: string[]) =>
            directorApi.payWorkerDays(workerId, dates, {
                ...(typedOverride !== null && canManageRates
                    ? { rateOverride: typedOverride }
                    : {}),
            }),
        onSuccess: (result) => {
            // The days as they are («Щ-7» D4); `period` from an older server.
            toast.success(
                `Оплачено ${result.days} дн. за ${result.days_phrase ?? result.period}: ${money(result.total_amount)} (${result.rates})`,
            );
            // Only on success (invariant 29): a refused payment leaves the
            // ticks standing, because the days are still owed.
            setSelected(new Set());
            setOverride('');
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
    // «M2-21a»: the server refuses these on the reader's own card, whichever of
    // the three screens opened the panel, so none of them draws the control.
    const ownHoursLocked = data.worker.own_hours_locked === true;
    const canPay = viewerMayPay && !ownHoursLocked;
    const canOverride = viewerMayOverride && !ownHoursLocked;
    // «БХ-5»: null — «Виплати ведуться з» is empty and no debt is claimed;
    // undefined — an older server, drawn as before.
    const counted = debtCounted(data.payouts_from);
    const byDate = new Map<string, PayDay>(data.days.map((day) => [day.date, day]));
    const byAbsence = new Map<string, string>(data.absences.map((a) => [a.date, a.reason]));
    // An unpaid day from another month is opened from its row; the month's
    // days do not hold it, the unpaid list does.
    const dayOf = (iso: string): PayDay | undefined =>
        byDate.get(iso) ?? data.unpaid.find((owed) => owed.date === iso);
    const focusDay = focusDate ? byDate.get(focusDate) : undefined;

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

    /** Puts the named days into the payment, or takes them out. */
    const setDays = (dates: readonly string[], on: boolean) => {
        setSelected((prev) => {
            const next = new Set(prev);
            for (const date of dates) {
                if (on) next.add(date);
                else next.delete(date);
            }
            return next;
        });
    };

    // «Щ-7» D2 on an owed cell. Mouse and pen only: a touch press starts
    // nothing here, the tap's click toggles the day and the page still scrolls.
    const pressOwed = (iso: string, event: React.PointerEvent<HTMLButtonElement>) => {
        pressed.current = null;
        if (event.pointerType === 'touch' || event.button !== 0) return;
        // A pen keeps the pointer on the cell it pressed; let the cells it
        // crosses hear it.
        const cell = event.currentTarget;
        if (cell.hasPointerCapture?.(event.pointerId)) cell.releasePointerCapture(event.pointerId);
        pressed.current = iso;
        setFocusDate(iso);
        const from = anchor.current;
        if (event.shiftKey && from && from !== iso) {
            // Every owed day between the two takes the state the last pressed one has.
            const [low, high] = from < iso ? [from, iso] : [iso, from];
            setDays(
                data.unpaid
                    .filter((owed) => owed.date >= low && owed.date <= high)
                    .map((owed) => owed.date),
                selected.has(from),
            );
        } else {
            const on = !selected.has(iso);
            setDays([iso], on);
            sweep.current = { on };
        }
        anchor.current = iso;
    };

    const crossOwed = (iso: string, event: React.PointerEvent<HTMLButtonElement>) => {
        if (!sweep.current || event.pointerType === 'touch') return;
        setDays([iso], sweep.current.on);
    };

    const clickOwed = (iso: string, event: React.MouseEvent<HTMLButtonElement>) => {
        // `detail` 0 is a keyboard press; anything else after a mouse or pen
        // press on this same day was already counted by the press.
        const counted = event.detail !== 0 && pressed.current === iso;
        pressed.current = null;
        if (counted) return;
        toggleSelected(iso);
        anchor.current = iso;
        setFocusDate(iso);
    };

    // What the reckoning reads: the picked days, or the whole debt when none
    // are picked — the lines then answer «what is owed» and pay nothing. The
    // debt is the `owed` days («БХ-5»): a day «до обліку виплат» is payable
    // when picked, and never part of «what is owed».
    const reckoned =
        selectedDays.length > 0
            ? selectedDays
            : data.unpaid.filter((day) => payStateOf(day) === 'owed');
    const lines = rateLines(reckoned);
    const reckonedAmount = reckoned.reduce((sum, day) => sum + day.amount, 0);
    const selectedHours = selectedDays.reduce((sum, day) => sum + day.hours, 0);
    // What the bar names is what will be paid: the one-off amount's preview
    // when the field holds one (the server's figure may differ by kopiyky, so
    // it says «попередньо» as the preview line does), the list's sum otherwise.
    const selectedSum =
        typedOverride !== null
            ? `попередньо ${money(selectedHours * typedOverride)}`
            : money(selectedAmount);
    // A typed one-off amount is never folded out of sight: it prices the payment.
    const tallyOpen = showTally || override.trim() !== '';

    const settle = async () => {
        const dates = selectedDays.map((day) => day.date);
        if (dates.length === 0 || overrideInvalid) return;
        const ok = await confirm({
            title: `Оплатити ${dates.length} дн.?`,
            message: (
                <span className="flex flex-col gap-2">
                    {/* «Щ-7» D4/D6: the exact days and the sum, never first–last. */}
                    <b className="text-ink">
                        {data.worker.full_name}: {dates.length} дн., {daysPhrase(dates)}
                    </b>
                    <span>До оплати: {selectedSum}.</span>
                    <span>
                        {typedOverride !== null
                            ? `Сума, введена вручну: ${perHour(typedOverride)} за кожну годину.`
                            : 'Кожен день за ставкою, що діяла того дня.'}{' '}
                        Суму порахує сервер.
                    </span>
                </span>
            ),
            confirmLabel: 'Оплатити',
        });
        if (ok) pay.mutate(dates);
    };

    return (
        <div className="flex flex-col gap-4">
            {/* THE RATE («Щ»): read behind export_salary; its writes behind
                manage_pay_rates since «БХ-2a», drawn disabled without it. */}
            {canPay && <PersonPayRate workerId={workerId} canEdit={canManageRates} />}
            {ownHoursLocked && (
                <p className="m-0 text-sm text-ink-muted">
                    Власні години та оплату править керівник.
                </p>
            )}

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

            {/* CALENDAR — `select-none`: a mouse sweep must not select text */}
            <div className="select-none">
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
                                // «Щ-7» D1: an owed day is a pick for whoever pays —
                                // and since «БХ-5» a day «до обліку виплат» too:
                                // paying an old day stays possible.
                                const owed = day !== undefined && !day.paid;
                                const untracked =
                                    day !== undefined && payStateOf(day) === 'untracked';
                                const picked = owed && cell.iso !== null && selected.has(cell.iso);
                                // Four states and four looks, because the
                                // question is which of them a day is: paid,
                                // worked-and-owed, settled as absent, or not
                                // a working day at all.
                                let look = 'border-line bg-surface text-ink-muted';
                                if (day?.paid)
                                    look = 'border-success/30 bg-success/15 text-success';
                                else if (untracked) look = 'border-line bg-surface text-ink';
                                else if (day) look = 'border-warning/40 bg-warning/15 text-warning';
                                else if (reason) look = 'border-line bg-surface text-ink-subtle';
                                if (picked) look += ' ring-2 ring-accent';
                                // The panel's day, outlined — the selection keeps the ring.
                                const panelDay = cell.iso !== null && cell.iso === shownDay;
                                if (panelDay) look += ' outline-2 outline-offset-1 outline-ink';

                                const body = cell.day !== null && (
                                    <>
                                        {/* The pick is a tick as well as a ring,
                                            never carried by colour alone. */}
                                        {picked && (
                                            <span
                                                aria-hidden="true"
                                                data-testid="cell-tick"
                                                // «Р-27y»: on a phone the cell is ≈ 45 px and a
                                                // tick inside it covered the day's number, so
                                                // below `sm` it sits on the corner.
                                                className="absolute -top-1 -right-1 z-10 flex h-3.5 w-3.5 items-center justify-center rounded-full bg-accent text-on-accent sm:top-0.5 sm:right-0.5 sm:h-4 sm:w-4"
                                            >
                                                <Check size={10} strokeWidth={3} />
                                            </span>
                                        )}
                                        <div className="text-xs font-semibold">{cell.day}</div>
                                        {day && (
                                            <div className="text-[10px] leading-tight sm:text-[11px]">
                                                <div>{day.hours}</div>
                                                <CellSum amount={day.amount} />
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

                                const classes = `relative min-h-[54px] rounded-md border px-0.5 py-1 text-center sm:px-1 ${
                                    cell.iso ? look : 'border-transparent'
                                }`;

                                if (owed && canPay && cell.iso) {
                                    const iso = cell.iso;
                                    return (
                                        <button
                                            key={iso}
                                            type="button"
                                            className={classes}
                                            title={untracked ? 'до обліку виплат' : undefined}
                                            aria-label={`Обрати день ${formatFullDate(iso)} до оплати${
                                                untracked ? ', до обліку виплат' : ''
                                            }`}
                                            aria-pressed={picked}
                                            aria-current={panelDay ? 'date' : undefined}
                                            onPointerDown={(event) => pressOwed(iso, event)}
                                            onPointerEnter={(event) => crossOwed(iso, event)}
                                            onClick={(event) => clickOwed(iso, event)}
                                        >
                                            {body}
                                        </button>
                                    );
                                }

                                // A paid day opens its receipt for anyone who
                                // sees it; any other day opens for correction
                                // when the viewer may correct days. Otherwise
                                // it is a reading, not a control.
                                const opens =
                                    cell.iso !== null && (canOverride || day?.paid === true);
                                if (opens && cell.iso) {
                                    const iso = cell.iso;
                                    return (
                                        <button
                                            key={iso}
                                            type="button"
                                            className={classes}
                                            title={reason ? REASON_LABELS[reason] : undefined}
                                            aria-label={`Відкрити день ${formatFullDate(iso)}`}
                                            aria-current={panelDay ? 'date' : undefined}
                                            onClick={() => {
                                                setFocusDate(iso);
                                                setOpened({ date: iso, form: false });
                                            }}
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
                                        aria-current={panelDay ? 'date' : undefined}
                                    >
                                        {body}
                                    </div>
                                );
                            })}
                        </div>
                    ))}
                </div>
            </div>

            {/* THE PRESSED DAY («Р-27y» D1): the press keeps picking; this
                line is where the day's hours are changed */}
            {focusDay && focusDate && (
                <div
                    className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between"
                    data-testid="pressed-day"
                >
                    <span className="text-sm">
                        <b>{weekdayDate(focusDate)}</b> · {focusLine(focusDay)}
                        {focusDay.marked_by && (
                            <span className="text-ink-muted"> · Явка: {focusDay.marked_by}</span>
                        )}
                    </span>
                    {canOverride && (
                        <Button
                            variant="secondary"
                            size="sm"
                            className="w-full sm:w-auto"
                            onClick={() => setOpened({ date: focusDate, form: true })}
                        >
                            <Pencil size={14} aria-hidden="true" />
                            Змінити години
                        </Button>
                    )}
                </div>
            )}

            {/* THE BAR («Щ-7» D3): what the press will pay, named before it is pressed */}
            {canPay && data.unpaid.length > 0 && (
                <Card padding="sm" surface="raised">
                    <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                        {selectedDays.length > 0 ? (
                            <span className="font-semibold" data-testid="pay-bar-sum">
                                До оплати: {selectedDays.length} дн. · {selectedSum}
                            </span>
                        ) : (
                            <span className="text-sm text-ink-muted">
                                Оберіть дні в календарі або нижче
                            </span>
                        )}
                        <Button
                            variant="success"
                            size="sm"
                            className="w-full sm:w-auto"
                            onClick={() => void settle()}
                            isLoading={pay.isPending}
                            // The reason is the line beside it, or the line under the field.
                            disabled={selectedDays.length === 0 || overrideInvalid}
                        >
                            <Banknote size={16} aria-hidden="true" />
                            {selectedDays.length > 0
                                ? `Оплатити ${selectedDays.length} дн. · ${selectedSum}`
                                : 'Оплатити'}
                        </Button>
                    </div>
                </Card>
            )}

            {/* THE DEBT */}
            <Card padding="sm" surface="raised">
                <div className="flex flex-col gap-2">
                    {/* «БХ-5»: «Усі … оплачені» only when a date is set and
                        nothing is owed; with no date the screen claims nothing. */}
                    {!counted && (
                        <div className="text-sm text-ink-muted">
                            Виплати в системі не ведуться - борг не рахується.
                        </div>
                    )}
                    {counted && data.debt.days === 0 && (
                        <div className="text-sm font-semibold text-success">
                            Усі відпрацьовані дні оплачені
                        </div>
                    )}
                    {counted && data.debt.days > 0 && (
                        <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-sm">
                                Не оплачено <b>{data.debt.days}</b> дн. ({hours(data.debt.hours)})
                                {data.debt.oldest && `, з ${formatFullDate(data.debt.oldest)}`}
                            </span>
                            <Badge tone="warning">{money(data.debt.amount)}</Badge>
                        </div>
                    )}
                    {canPay && tallyOpen && reckoned.length > 0 && (
                        <div className="flex flex-col gap-1 text-sm">
                            {lines.map((line) => (
                                <div
                                    key={`${line.label}|${line.amount}`}
                                    className="flex flex-wrap justify-between gap-2"
                                >
                                    <span className="text-ink-muted">
                                        {line.label} {perHour(line.amount)} × {hours(line.hours)}
                                    </span>
                                    <span className="font-semibold">{money(line.total)}</span>
                                </div>
                            ))}
                            <div className="flex justify-between gap-2 border-t border-line pt-1">
                                <span>
                                    Разом
                                    {selectedDays.length > 0 ? ' за обрані дні' : ''}
                                </span>
                                <span className="font-semibold">{money(reckonedAmount)}</span>
                            </div>
                            <Input
                                label={`Інша сума для цих днів, ${PER_HOUR}`}
                                inputSize="sm"
                                inputMode="decimal"
                                value={override}
                                onChange={(e) => setOverride(e.target.value)}
                                // «БХ-2a»: a typed amount re-prices the days — the
                                // rules' right; without it the reason stands under it.
                                disabled={!canManageRates}
                                hint={
                                    canManageRates
                                        ? 'Порожньо - кожен день за своєю ставкою'
                                        : RATES_LOCKED_REASON
                                }
                                error={overrideInvalid ? OVERRIDE_INVALID : undefined}
                            />
                            {typedOverride !== null && selectedDays.length > 0 && (
                                <div className="text-xs text-ink-muted">
                                    Попередньо: {hours(selectedHours)} × {perHour(typedOverride)} ={' '}
                                    {money(selectedHours * typedOverride)}, сервер перерахує
                                </div>
                            )}
                        </div>
                    )}
                    {canPay && reckoned.length > 0 && (
                        <div className="flex flex-wrap gap-2">
                            <Button
                                variant="ghost"
                                size="sm"
                                onClick={() => setShowTally((open) => !open)}
                            >
                                {tallyOpen ? 'Згорнути розрахунок' : 'Розрахувати зараз'}
                            </Button>
                        </div>
                    )}
                </div>
            </Card>

            {/* THE DAYS OWED: the same selection as rows with their amounts */}
            {data.unpaid.length > 0 && (
                <div className="flex flex-col gap-2 border-t border-line pt-3">
                    {canPay && (
                        <div className="flex flex-wrap items-end gap-2">
                            <Button
                                variant="secondary"
                                size="sm"
                                onClick={() =>
                                    setSelected(new Set(data.unpaid.map((owed) => owed.date)))
                                }
                            >
                                Обрати всі
                            </Button>
                            <Button
                                variant="secondary"
                                size="sm"
                                disabled={selectedDays.length === 0}
                                onClick={() => setSelected(new Set())}
                            >
                                Очистити
                            </Button>
                            <DateField
                                label="З дати"
                                inputSize="sm"
                                value={rangeFrom}
                                onChange={(iso) => setRangeFrom(iso ?? '')}
                            />
                            <DateField
                                label="По дату"
                                inputSize="sm"
                                value={rangeTo}
                                onChange={(iso) => setRangeTo(iso ?? '')}
                            />
                            <Button
                                variant="secondary"
                                size="sm"
                                disabled={rangeDays.length === 0}
                                onClick={() =>
                                    setDays(
                                        rangeDays.map((owed) => owed.date),
                                        true,
                                    )
                                }
                            >
                                Додати період
                                {rangeDays.length > 0 && ` (${rangeDays.length} дн.)`}
                            </Button>
                        </div>
                    )}
                    <div className="flex flex-col gap-1">
                        {data.unpaid.map((owed) => {
                            // Wraps rather than truncates: at 375 px the cut
                            // fell on the rate, the one thing the line says.
                            const text = (
                                <span className="min-w-0 break-words text-ink-muted">
                                    {dayMonth(owed.date)} · {owed.spec_label} · {dayRate(owed)}
                                    {/* «БХ-5»: payable, and no debt. */}
                                    {payStateOf(owed) === 'untracked' && (
                                        <span className="text-ink-subtle"> · до обліку виплат</span>
                                    )}
                                </span>
                            );
                            return (
                                <div
                                    key={owed.date}
                                    className="flex items-start justify-between gap-2 text-sm"
                                >
                                    {canPay ? (
                                        <label className="flex min-w-0 cursor-pointer items-start gap-2">
                                            <input
                                                type="checkbox"
                                                className="mt-0.5 accent-accent"
                                                checked={selected.has(owed.date)}
                                                onChange={() => toggleSelected(owed.date)}
                                            />
                                            {text}
                                        </label>
                                    ) : (
                                        text
                                    )}
                                    <span className="flex shrink-0 items-start gap-3">
                                        <span className="font-semibold">{money(owed.amount)}</span>
                                        {/* «Щ-7» D1: an owed day's correction
                                            lives at its row — the press on the
                                            calendar picks the day for payment. */}
                                        {canOverride && (
                                            <button
                                                type="button"
                                                className="font-semibold text-accent-text hover:underline"
                                                aria-label={`Змінити день ${formatFullDate(owed.date)}`}
                                                onClick={() =>
                                                    setOpened({ date: owed.date, form: true })
                                                }
                                            >
                                                Змінити
                                            </button>
                                        )}
                                    </span>
                                </div>
                            );
                        })}
                    </div>
                </div>
            )}

            {/* «ПР-3»: the second pay line — the same block as the premium
                section of «Оплати», behind the right its routes ask for.
                Folded, so a dossier opened to read the calendar computes no
                period. */}
            {viewerMayPay && (
                <Collapsible
                    title="Премія за перевиконання норми"
                    storageKey="worker_payments_premium"
                >
                    <PremiumPerson workerId={workerId} />
                </Collapsible>
            )}

            {/* ONE DAY, OPENED */}
            {opened && (
                <PayDayModal
                    // A new day is a new form: nothing typed for one day carries over.
                    key={opened.date}
                    workerId={workerId}
                    workerName={data.worker.full_name}
                    date={opened.date}
                    day={dayOf(opened.date)}
                    absenceReason={byAbsence.get(opened.date)}
                    canOverride={canOverride}
                    canPay={canPay}
                    shipped={data.shipped_days?.[opened.date]}
                    mayCorrectShipped={data.may_correct_exported}
                    startEditing={opened.form}
                    onClose={() => setOpened(null)}
                />
            )}
        </div>
    );
}
