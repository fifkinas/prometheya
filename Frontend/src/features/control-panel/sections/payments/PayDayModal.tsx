import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Banknote, Undo2 } from 'lucide-react';

import { dayExportedFrom, directorApi, type DayExported, type PayDay } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Input, Modal, Select, useConfirm, useToast } from '@/components/ui';
import { REASON_LABELS } from '@/features/control-panel/sections/director.utils';
import { REASON_OPTIONS } from '@/features/control-panel/sections/dossier/attendance.utils';
import ExportedDayConfirm from '@/features/control-panel/sections/payments/ExportedDayConfirm';
import {
    hours,
    markedByLine,
    voidedLine,
} from '@/features/control-panel/sections/payments/payments.utils';
import { money } from '@/lib/money';
import { formatFullDate } from '@/lib/date';

interface PayDayModalProps {
    workerId: number;
    workerName: string;
    /** The ISO date of the cell that was clicked. */
    date: string;
    /** The worked-day view for that date, when the month has one. */
    day: PayDay | undefined;
    /** The absence reason CODE, when the day settled as «не був». */
    absenceReason: string | undefined;
    /** `override_attendance` — whether the correction form is drawn at all. */
    canOverride: boolean;
    /** `export_salary` — whether the receipt may be cancelled from here. */
    canPay: boolean;
    onClose: () => void;
}

interface DayDraft {
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason: string;
}

/**
 * The starting state of the correction form: what the calendar already says
 * about this date. A blank cell starts as a standard present day — 9 hours, the
 * plant's ordinary day: the same value the dossier's form seeds («ДФ-3», D8) and
 * the books prefill (`own_shift.PREFILL_HOURS`). It said 8 until 17.11.2026, so
 * a correction made without looking paid an hour short. The server refuses the
 * write anyway when no foreman filed a shift for the date, and its 409 names
 * that in words.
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

/**
 * One day of the payments calendar, opened for correction.
 *
 * The owner's ask (28.08.2026): fix a day right where its money is looked at,
 * instead of walking to the attendance board first. The write is the same
 * `override-day` the dossier uses — into every shift of the date that holds
 * the person, else the actor's own («Х-8») — so the two doors lead to the
 * same room.
 *
 * A settled day also shows its receipt here, and the receipt does not follow
 * the correction: what was handed over is what was handed over, and when the
 * timesheet moves afterwards the difference stays visible on purpose. The only
 * undo is cancelling the receipt whole, which puts its days back into the debt.
 *
 * A cancelled receipt does not disappear («Ш-6»): it stays under the day,
 * struck through, with who cancelled it and when — and with no button, because
 * there is nothing left to cancel.
 */
export default function PayDayModal({
    workerId,
    workerName,
    date,
    day,
    absenceReason,
    canOverride,
    canPay,
    onClose,
}: PayDayModalProps) {
    const [draft, setDraft] = useState<DayDraft>(() => draftFor(day, absenceReason));
    // «Х-9»: what the last refused write said — the consequences of a shipped
    // day, or one sentence — rendered inside the modal, never as a toast.
    const [exported, setExported] = useState<DayExported | null>(null);
    const [refusal, setRefusal] = useState<string | null>(null);
    // The server's sentence after a confirmed correction: the modal stays open
    // and says it, because «файл з'явиться за хвилину» is a state, not a toast.
    const [corrected, setCorrected] = useState<string | null>(null);
    const confirm = useConfirm();
    const toast = useToast();
    const queryClient = useQueryClient();

    // A changed form makes the consequences on screen stale: the «after» and
    // the money line were the server's answer about the previous values.
    const edit = (next: DayDraft) => {
        setDraft(next);
        setExported(null);
        setRefusal(null);
        setCorrected(null);
    };

    const override = useMutation({
        mutationFn: (correction?: { reason: string }) =>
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
            setExported(null);
            setRefusal(null);
            if (correction) {
                setCorrected(res.message);
                return;
            }
            toast.success(res.message || 'Явку перезаписано в усіх бригадирів');
            onClose();
        },
        // The server's own words, once (invariant 29): a shipped day comes back
        // with its consequences and is answered here; anything else is said as
        // one sentence inside the modal.
        onError: (error: Error) => {
            const facts = dayExportedFrom(error);
            setExported(facts);
            setRefusal(facts ? null : error.message);
        },
    });

    const voidPayout = useMutation({
        mutationFn: (payoutId: number) => directorApi.voidPayout(payoutId),
        onSuccess: (res) => {
            // «БХ-5»: the journal's own sentence — «повернуто в борг» only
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
                `Чек №${day.payout_id} (${workerName}) буде скасовано цілком — усі його дні ` +
                'повернуться в борг. Часткового скасування немає: якщо помилковим був один день, ' +
                'скасуйте чек і оплатіть правильні дні заново.',
            confirmLabel: 'Скасувати виплату',
            danger: true,
        });
        if (ok) voidPayout.mutate(day.payout_id);
    };

    // The receipt's hours and the timesheet's, compared as the strings the
    // reader sees: both came through the same one-way rounding on the server.
    const receiptDiffers = day?.receipt != null && day.receipt.hours !== day.hours;

    return (
        <Modal isOpen onClose={onClose} title={formatFullDate(date)} size="sm">
            <div className="flex flex-col gap-4">
                {/* WHAT THE CALENDAR SAYS */}
                {day ? (
                    <div className="flex flex-col gap-1 text-sm text-ink-muted">
                        <span>
                            {day.spec_label} · {hours(day.hours)} — {money(day.amount)}
                        </span>
                        {/* «Р-12»: the answer to «хто мені це поставив», where
                            the argument is actually had. An absence is said
                            out loud rather than left as a gap — a blank line
                            here reads as «nobody marked it», which is the one
                            thing it does not mean. */}
                        <span className="text-xs">
                            {markedByLine(day.marked_by, day.marked_at) ??
                                'Хто відмітив — не записано: позначка давніша за цей запис.'}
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
                            settled, so a receipt with gaps never reads as the
                            whole stretch paid. Absent from an older server. */}
                        {day.receipt.days_phrase && (
                            <div className="text-xs text-ink-muted">
                                Чек №{day.payout_id}: {day.receipt.days} дн. —{' '}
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

                {/* THE CORRECTION - the same override-day the dossier writes */}
                {canOverride && (
                    <div className="flex flex-col gap-3 rounded-lg border border-accent/30 bg-accent/5 p-4">
                        <span className="overline">Корекція явки (всі бригадири)</span>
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
                                onChange={(e) => edit({ ...draft, absence_reason: e.target.value })}
                            />
                        )}
                        {corrected ? (
                            <p role="status" className="text-sm font-semibold text-success">
                                {corrected}
                            </p>
                        ) : exported ? (
                            <ExportedDayConfirm
                                facts={exported}
                                pending={override.isPending}
                                onConfirm={(reason) => override.mutate({ reason })}
                            />
                        ) : (
                            <>
                                {refusal && (
                                    <p role="alert" className="text-sm text-danger">
                                        {refusal}
                                    </p>
                                )}
                                <Button
                                    variant="outline"
                                    onClick={() => override.mutate(undefined)}
                                    isLoading={override.isPending}
                                >
                                    Перезаписати явку в усіх бригадирів
                                </Button>
                            </>
                        )}
                    </div>
                )}
            </div>
        </Modal>
    );
}
