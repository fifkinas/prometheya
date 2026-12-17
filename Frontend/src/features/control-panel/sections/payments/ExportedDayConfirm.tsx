import { useId, useState } from 'react';

import type { DayExported } from '@/api/director.api';
import { Button } from '@/components/ui';
import { hours } from '@/features/control-panel/sections/payments/payments.utils';
import { money } from '@/lib/money';

/** The server's floor for the reason (services/exported_day.py, MIN_REASON). */
export const MIN_REASON = 5;

const TEXTAREA =
    'w-full resize-y rounded-md border border-line bg-surface-raised/50 px-4 py-3 text-base text-ink outline-none transition-colors focus:border-accent';

/** «28.10.2026» from the ISO date the server sends. */
function dayLabel(iso: string): string {
    const [y, m, d] = iso.split('-');
    return y && m && d ? `${d}.${m}.${y}` : iso;
}

/** «28.10 о 17:40», in the screen's own timezone; empty when unknown. */
function shippedAt(iso: string | null): string {
    if (!iso) return '';
    const at = new Date(iso);
    if (Number.isNaN(at.getTime())) return '';
    const day = at.toLocaleDateString('uk-UA', { day: '2-digit', month: '2-digit' });
    const time = at.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' });
    return ` ${day} о ${time}`;
}

/** A mark as the money line reads it: «9 год», «відсутній», «не відмічено». */
function markText(mark: DayExported['before']): string {
    if (!mark) return 'не відмічено';
    if (!mark.is_present) return 'відсутній';
    return hours(mark.hours + mark.minutes / 60);
}

interface ExportedDayConfirmProps {
    facts: DayExported;
    pending?: boolean;
    /** The block's own button. Left out, the block has none («Р-27y»). */
    onConfirm?: (reason: string) => void;
    /**
     * «Р-27y» (P-228 D3): the reason held by the window that owns the press.
     * Given, the block is a part of that window's form: no button of its own
     * (the window's «Зберегти …» is the one press), and no alert role, since
     * it stands open before anything was refused.
     */
    reason?: string;
    onReasonChange?: (reason: string) => void;
}

/**
 * «Х-9» (owner, 29.10.2026): a mark rewritten on a day already on Drive.
 *
 * The refusal used to arrive as a toast — once per shift, four of them on the
 * owner's screen — and the way past it was three acts on two screens. Now the
 * server's 409 carries what a confirmed press will do, and this block says it
 * where the press is made: when the day was shipped and as which file, the
 * four consequences, a reason, and one button. There is no `useConfirm` after
 * it: this block IS the confirmation, and a second dialog would ask the same
 * question twice.
 */
export default function ExportedDayConfirm({
    facts,
    pending = false,
    onConfirm,
    reason: heldReason,
    onReasonChange,
}: ExportedDayConfirmProps) {
    const [ownReason, setOwnReason] = useState('');
    const inline = onReasonChange !== undefined;
    const reason = inline ? (heldReason ?? '') : ownReason;
    const setReason = inline ? onReasonChange : setOwnReason;
    const reasonId = useId();
    const file = facts.files.find((f) => f.name)?.name;
    const who = facts.triggered_by_name ?? 'автоматично';
    const showMoney =
        facts.pay_before !== undefined &&
        facts.pay_after !== undefined &&
        facts.after !== undefined;
    const ready = reason.trim().length >= MIN_REASON;

    return (
        <div
            role={inline ? undefined : 'alert'}
            className="flex flex-col gap-3 rounded-lg border border-danger/40 bg-danger/5 p-4"
        >
            <p className="text-sm font-semibold text-ink">
                Табель за {dayLabel(facts.work_date)} зведено{shippedAt(facts.exported_at)} ({who})
                {file ? `, файл ${file}` : ''}.
            </p>

            <div className="flex flex-col gap-1 text-sm text-ink">
                <span className="font-semibold">Що станеться:</span>
                <ul className="flex list-disc flex-col gap-1 pl-5 text-ink-muted">
                    <li>день розблокується, явку буде перезаписано;</li>
                    <li>
                        буде сформовано корекцію №{facts.next_revision}: новий файл на Drive,
                        попередній перейменовано «(застаріло)»;
                    </li>
                    <li>керівників повідомлять у Telegram;</li>
                    {showMoney && (
                        <li className="tnum">
                            {markText(facts.before)} → {markText(facts.after)},{' '}
                            {money(facts.pay_before ?? 0)} → {money(facts.pay_after ?? 0)}.
                        </li>
                    )}
                </ul>
            </div>

            <div className="flex flex-col gap-2">
                <label htmlFor={reasonId} className="text-sm font-semibold text-ink">
                    Причина
                </label>
                <textarea
                    id={reasonId}
                    rows={2}
                    maxLength={300}
                    required
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                    placeholder="Наприклад: лікарняний принесли після зведення"
                    className={TEXTAREA}
                />
            </div>

            {onConfirm && (
                <Button
                    variant="danger"
                    disabled={!ready}
                    isLoading={pending}
                    onClick={() => onConfirm(reason.trim())}
                >
                    Перезаписати і сформувати корекцію №{facts.next_revision}
                </Button>
            )}
        </div>
    );
}
