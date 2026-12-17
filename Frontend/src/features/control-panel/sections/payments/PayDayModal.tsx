import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Banknote, Pencil, Undo2 } from 'lucide-react';

import {
    dayExportedFrom,
    directorApi,
    type DayExported,
    type PayDay,
    type ShippedDay,
} from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Input, Modal, Select, useConfirm, useToast } from '@/components/ui';
import { REASON_LABELS } from '@/features/control-panel/sections/director.utils';
import { REASON_OPTIONS } from '@/features/control-panel/sections/dossier/attendance.utils';
import ExportedDayConfirm, {
    MIN_REASON,
} from '@/features/control-panel/sections/payments/ExportedDayConfirm';
import {
    hours,
    markedByLine,
    voidedLine,
    weekdayDate,
} from '@/features/control-panel/sections/payments/payments.utils';
import { money } from '@/lib/money';

interface PayDayModalProps {
    workerId: number;
    workerName: string;
    /** The ISO date of the day that was opened. */
    date: string;
    /** The worked-day view for that date, when there is one. */
    day: PayDay | undefined;
    /** The absence reason CODE, when the day settled as «не був». */
    absenceReason: string | undefined;
    /** `override_attendance`: whether the hours may be changed from here. */
    canOverride: boolean;
    /** `export_salary`: whether the receipt may be cancelled from here. */
    canPay: boolean;
    /**
     * «Р-27y» (P-228 D3): the day is on Drive, with what its confirmation says
     * first. Given, the reason is asked in this window before the press.
     */
    shipped?: ShippedDay | undefined;
    /**
     * «Р-27y»: whether this reader may change a shipped day. False draws the
     * sentence saying who may instead of the reason; undefined is an older
     * server, which tells it by refusing the press.
     */
    mayCorrectShipped?: boolean | undefined;
    /**
     * Opened by «Змінити години» or a row's «Змінити»: a paid day shows its
     * form at once instead of behind the receipt's own button.
     */
    startEditing?: boolean;
    onClose: () => void;
}

interface DayDraft {
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason: string;
}

/**
 * The starting state of the form: what the calendar already says about this
 * date. A blank day starts as a standard present day, 9 hours, the plant's
 * ordinary day: the same value the dossier's form seeds («ДФ-3», D8) and the
 * books prefill (`own_shift.PREFILL_HOURS`). It said 8 until 17.11.2026, so a
 * correction made without looking paid an hour short. The server refuses the
 * write anyway when no foreman filed a shift for the date, and says so.
 */
function draftFor(day: PayDay | undefined, absenceReason: string | undefined): DayDraft {
    if (day) {
        const whole = Math.floor(day.hours);
        return {
            is_present: true,
            hours: whole,
            minutes: Math.round((day.hours - whole) * 60),
            absence_reason: '',
        };
    }
    if (absenceReason) {
        return { is_present: false, hours: 0, minutes: 0, absence_reason: absenceReason };
    }
    return { is_present: true, hours: 9, minutes: 0, absence_reason: '' };
}

/** The shipped day as the «Х-9» block reads it: the pay read's facts in its shape. */
function shippedFacts(date: string, shipped: ShippedDay): DayExported {
    return {
        code: 'day_exported',
        detail: '',
        work_date: date,
        exported_at: shipped.exported_at,
        triggered_by_name: shipped.triggered_by_name,
        revision: shipped.revision,
        next_revision: shipped.next_revision,
        files: shipped.file_name ? [{ name: shipped.file_name, link: null }] : [],
    };
}

/** The server's sentence for a reader without `correct_exported_day` (`no_right_refusal`). */
function noRightSentence(date: string): string {
    const [y, m, d] = date.split('-');
    return (
        `Табель за ${d}.${m}.${y} вже зведено. Зміну після зведення вносить ` +
        'директор, керівник зміни або програміст з картки людини.'
    );
}

/**
 * One day of the payments calendar, opened.
 *
 * The owner's ask (28.08.2026): fix a day right where its money is looked at.
 * The write is the same `override-day` the dossier uses: into every shift of
 * the date that holds the person, else the actor's own («Х-8»).
 *
 * «Р-27y» (P-228, 16.12.2026): the window says the new sum before saving.
 * «Було 9 год, 1 350 ₴. Стане 8 год × 150 ₴ = 1 200 ₴.» is hours × the rate
 * the day's row already carries, so nothing here prices a day the server has
 * not; a day without a row shows no money until it is saved. The button names
 * the act («Зберегти 8 год», «Зберегти: відсутній»). A day already on Drive
 * asks for its reason here, before the press, so one press writes and starts
 * the correction; when the read could not say so (an older server, or the day
 * was shipped meanwhile) the refused press opens the same block.
 *
 * A settled day shows its receipt first, and the receipt does not follow the
 * correction: what was handed over is what was handed over, and the difference
 * stays visible (D4, until the accounting answers P-223). The only undo of a
 * receipt is cancelling it whole, which puts its days back into the debt. A
 * cancelled receipt stays under the day, struck through («Ш-6»).
 */
export default function PayDayModal({
    workerId,
    workerName,
    date,
    day,
    absenceReason,
    canOverride,
    canPay,
    shipped,
    mayCorrectShipped,
    startEditing = false,
    onClose,
}: PayDayModalProps) {
    const [draft, setDraft] = useState<DayDraft>(() => draftFor(day, absenceReason));
    // A paid day keeps its receipt in front; the form opens on its button.
    const [editing, setEditing] = useState(startEditing || !day?.paid);
    // «Х-9» learnt from a refused press, when the read did not say it.
    const [refusedFacts, setRefusedFacts] = useState<DayExported | null>(null);
    const [reason, setReason] = useState('');
    const [refusal, setRefusal] = useState<string | null>(null);
    // The server's sentence after a correction of a shipped day: the window
    // stays open and says it, because «файл з'явиться за хвилину» is a state.
    const [corrected, setCorrected] = useState<string | null>(null);
    const confirm = useConfirm();
    const toast = useToast();
    const queryClient = useQueryClient();

    const facts = refusedFacts ?? (shipped ? shippedFacts(date, shipped) : null);
    // Only the read can say «not yours to change»; a refused press is a holder.
    const barred = refusedFacts === null && shipped !== undefined && mayCorrectShipped === false;

    const edit = (next: DayDraft) => {
        setDraft(next);
        setRefusal(null);
        setCorrected(null);
    };

    const override = useMutation({
        mutationFn: (correction: { reason: string } | null) =>
            directorApi.overrideDayAttendance(workerId, date, {
                is_present: draft.is_present,
                hours: draft.is_present ? draft.hours || 0 : 0,
                minutes: draft.is_present ? draft.minutes || 0 : 0,
                absence_reason: draft.is_present ? null : draft.absence_reason || 'sick',
                ...(correction ? { confirm_correction: true, reason: correction.reason } : {}),
            }),
        onSuccess: (res, correction) => {
            // The whole director branch: the day just changed for the payments
            // calendar, the dashboard and the dossier alike.
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            setRefusal(null);
            if (correction) {
                setCorrected(res.message);
                return;
            }
            toast.success(res.message || 'Години збережено');
            onClose();
        },
        // The server's own words, once (invariant 29): a shipped day comes back
        // with its facts and the reason is asked here; anything else is said
        // as one sentence inside the window.
        onError: (error: Error) => {
            const found = dayExportedFrom(error);
            if (found) {
                setRefusedFacts(found);
                setRefusal(null);
                return;
            }
            setRefusal(error.message);
        },
    });

    const voidPayout = useMutation({
        mutationFn: (payoutId: number) => directorApi.voidPayout(payoutId),
        onSuccess: (res) => {
            // «БХ-5»: the journal's own sentence: «повернуто в борг» only
            // when a returned day is a debt again.
            toast.success(
                res.owed_again === false
                    ? 'Виплату скасовано: запис про виплату знято, дні до обліку виплат'
                    : `Виплату скасовано: ${res.days} дн. повернуто в борг`,
            );
            void queryClient.invalidateQueries({ queryKey: directorKeys.allPayments });
            onClose();
        },
        onError: (error: Error) => toast.error(error.message),
    });

    const askThenVoid = async () => {
        if (day?.payout_id == null) return;
        const ok = await confirm({
            title: 'Скасувати виплату?',
            message:
                `Чек №${day.payout_id} (${workerName}) буде скасовано цілком: усі його дні ` +
                'повернуться в борг. Часткового скасування немає: якщо помилковим був один день, ' +
                'скасуйте чек і оплатіть правильні дні заново.',
            confirmLabel: 'Скасувати виплату',
            danger: true,
        });
        if (ok) voidPayout.mutate(day.payout_id);
    };

    // The receipt's hours and the timesheet's, compared as the reader sees
    // them: both came through the same one-way rounding on the server.
    const receiptDiffers = day?.receipt != null && day.receipt.hours !== day.hours;

    // «Стане»: the hours typed, priced at the rate the day's row carries.
    const newHours = draft.is_present ? (draft.hours || 0) + (draft.minutes || 0) / 60 : 0;
    const rate = day?.rate?.amount;
    const newAmount = rate !== undefined ? newHours * rate : null;
    const before = day
        ? `Було ${hours(day.hours)}, ${money(day.amount)}.`
        : absenceReason
          ? 'Було: відсутній.'
          : null;
    let after: string;
    if (!draft.is_present) after = 'Стане: відсутній.';
    else if (rate !== undefined && newAmount !== null)
        after = `Стане ${hours(newHours)} × ${money(rate)} = ${money(newAmount)}.`;
    else after = `Стане ${hours(newHours)}.`;
    const actLabel = draft.is_present ? `Зберегти ${hours(newHours)}` : 'Зберегти: відсутній';
    // D4: what a change of a paid day leaves beside its receipt.
    const paidDifference =
        day?.paid && day.receipt && newAmount !== null
            ? Math.abs(newAmount - day.receipt.amount)
            : null;
    const needsReason = facts !== null && !barred;
    const ready = !barred && (!needsReason || reason.trim().length >= MIN_REASON);

    return (
        <Modal
            isOpen
            onClose={onClose}
            title={weekdayDate(date, true)}
            description={workerName}
            size="sm"
        >
            <div className="flex flex-col gap-4">
                {/* WHAT THE CALENDAR SAYS */}
                {day ? (
                    <div className="flex flex-col gap-1 text-sm text-ink-muted">
                        <span>
                            {day.spec_label} · {hours(day.hours)}, {money(day.amount)}
                        </span>
                        {/* «Р-12»: the answer to «хто мені це поставив», where
                            the argument is actually had. */}
                        <span className="text-xs">
                            {markedByLine(day.marked_by, day.marked_at) ??
                                'Хто відмітив, не записано: позначка давніша за цей запис.'}
                        </span>
                    </div>
                ) : absenceReason ? (
                    <div className="text-sm text-ink-muted">
                        {REASON_LABELS[absenceReason] || 'Прогул'}
                    </div>
                ) : (
                    <div className="text-sm text-ink-muted">
                        Жоден бригадир не подав зміну з цим працівником за цю дату.
                    </div>
                )}

                {/* THE RECEIPT, when the day is settled */}
                {day?.paid && day.receipt && (
                    <div className="flex flex-col gap-2 rounded-lg border border-success/30 bg-success/10 px-4 py-3">
                        <div className="flex items-center gap-2 text-sm font-semibold text-success">
                            <Banknote size={16} aria-hidden="true" />
                            Оплачено: {money(day.receipt.amount)} за {hours(day.receipt.hours)}
                        </div>
                        {/* «Щ-7» D4: the whole receipt names exactly the days it
                            settled. Absent from an older server. */}
                        {day.receipt.days_phrase && (
                            <div className="text-xs text-ink-muted">
                                Чек №{day.payout_id}: {day.receipt.days} дн. ·{' '}
                                {day.receipt.days_phrase}
                                {day.receipt.total !== undefined &&
                                    ` · ${money(day.receipt.total)}`}
                            </div>
                        )}
                        {receiptDiffers && (
                            <div className="text-xs text-ink-muted">
                                Табель тепер каже {hours(day.hours)}. Виплата не зміниться, різниця
                                залишиться видимою.
                            </div>
                        )}
                        <div className="flex flex-wrap gap-2">
                            {canOverride && !editing && (
                                <Button
                                    variant="secondary"
                                    size="sm"
                                    onClick={() => setEditing(true)}
                                >
                                    <Pencil size={14} aria-hidden="true" />
                                    Змінити години
                                </Button>
                            )}
                            {canPay && (
                                <Button
                                    variant="outline"
                                    size="sm"
                                    onClick={() => void askThenVoid()}
                                    isLoading={voidPayout.isPending}
                                >
                                    <Undo2 size={14} aria-hidden="true" />
                                    Скасувати виплату
                                </Button>
                            )}
                        </div>
                    </div>
                )}

                {/* RECEIPTS CANCELLED FOR THIS DAY («Ш-6») */}
                {day?.voided_receipts?.map((voided) => (
                    <div
                        key={voided.payout_id}
                        className="flex flex-col gap-1 rounded-lg border border-line px-4 py-3 text-sm text-ink-muted"
                    >
                        <span className="line-through">
                            Чек №{voided.payout_id}: {money(voided.amount)} за {hours(voided.hours)}
                        </span>
                        <span className="text-xs">
                            {voidedLine(voided.voided_by_name, voided.voided_at)}
                        </span>
                    </div>
                ))}

                {/* THE HOURS: the same override-day the dossier writes */}
                {canOverride && editing && (
                    <>
                        <div className="flex flex-col gap-3 rounded-lg border border-accent/30 bg-accent/5 p-4">
                            <div className="flex gap-3">
                                <Button
                                    variant={draft.is_present ? 'success' : 'secondary'}
                                    size="sm"
                                    className="flex-1"
                                    aria-pressed={draft.is_present}
                                    onClick={() =>
                                        edit({ ...draft, is_present: true, absence_reason: '' })
                                    }
                                >
                                    Присутній
                                </Button>
                                <Button
                                    variant={!draft.is_present ? 'danger' : 'secondary'}
                                    size="sm"
                                    className="flex-1"
                                    aria-pressed={!draft.is_present}
                                    onClick={() =>
                                        edit({ ...draft, is_present: false, hours: 0, minutes: 0 })
                                    }
                                >
                                    Відсутній
                                </Button>
                            </div>
                            {draft.is_present ? (
                                <div className="flex gap-3">
                                    <Input
                                        label="Годин:"
                                        type="number"
                                        inputSize="sm"
                                        className="font-semibold"
                                        value={draft.hours === 0 ? '' : draft.hours}
                                        onChange={(e) =>
                                            edit({ ...draft, hours: Number(e.target.value) })
                                        }
                                    />
                                    <Input
                                        label="Хвилин:"
                                        type="number"
                                        inputSize="sm"
                                        className="font-semibold"
                                        value={draft.minutes === 0 ? '' : draft.minutes}
                                        onChange={(e) =>
                                            edit({ ...draft, minutes: Number(e.target.value) })
                                        }
                                    />
                                </div>
                            ) : (
                                <Select
                                    label="Причина відсутності:"
                                    selectSize="sm"
                                    className="font-semibold"
                                    options={REASON_OPTIONS}
                                    value={draft.absence_reason || 'sick'}
                                    onChange={(e) =>
                                        edit({ ...draft, absence_reason: e.target.value })
                                    }
                                />
                            )}
                            <p className="m-0 text-sm text-ink" data-testid="pay-day-change">
                                {before && <span>{before} </span>}
                                <b>{after}</b>
                            </p>
                            {paidDifference !== null && day?.payout_id != null && (
                                <p className="m-0 text-xs text-ink-muted">
                                    Цей день уже оплачено чеком №{day.payout_id}: чек не зміниться
                                    {paidDifference > 0
                                        ? `, різниця ${money(paidDifference)} залишиться видимою.`
                                        : '.'}
                                </p>
                            )}
                        </div>

                        {/* «Х-9», standing open when the day is on Drive (D3) */}
                        {barred ? (
                            <p role="note" className="m-0 text-sm text-ink-muted">
                                {noRightSentence(date)}
                            </p>
                        ) : (
                            facts &&
                            !corrected && (
                                <ExportedDayConfirm
                                    facts={facts}
                                    reason={reason}
                                    onReasonChange={setReason}
                                />
                            )
                        )}

                        {corrected ? (
                            <p role="status" className="m-0 text-sm font-semibold text-success">
                                {corrected}
                            </p>
                        ) : (
                            <div className="flex flex-col gap-2">
                                {refusal && (
                                    <p role="alert" className="m-0 text-sm text-danger">
                                        {refusal}
                                    </p>
                                )}
                                <Button
                                    variant={facts ? 'danger' : 'primary'}
                                    disabled={!ready}
                                    isLoading={override.isPending}
                                    onClick={() =>
                                        override.mutate(
                                            needsReason ? { reason: reason.trim() } : null,
                                        )
                                    }
                                >
                                    {actLabel}
                                </Button>
                                <p className="m-0 text-xs text-ink-muted">
                                    Відмітки бригадирів за цей день буде замінено.
                                </p>
                            </div>
                        )}
                    </>
                )}
            </div>
        </Modal>
    );
}
