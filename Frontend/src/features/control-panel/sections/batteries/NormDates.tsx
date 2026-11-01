/**
 * The dates a battery card's norms run from («КЯ-18»).
 *
 * A norm is a dated row since 31.10.2026: a change runs from a day, and the
 * days before it keep the norm they were worked under. Two pieces, both small
 * enough to sit inside the card's form without a modal of their own:
 *
 * - `NormSince` under each norm: «діє з 15.10.2026» while the number is the
 *   stored one («від початку обліку» for the seed, whose row runs from the
 *   floor of the record — «КЯ-18b»); the moment it is changed, a «Діє з» date
 *   field instead, today by default and never later — a past date is the
 *   correction, and says so. Under it, «виправлено: 20 з 29.10 по 31.10» when
 *   the change saved last is a correction a newer dated row ends before today
 *   («КЯ-18c»): the number above did not move, and this says why.
 * - `NormHistory`, the fold-out «Історія норм»: every row the card ever had,
 *   the latest «діє з» first — from which date, what norm, who, and when.
 */

import type { BatteryNorms, NormCorrection, NormTask } from '@/api/director.api';
import { Input } from '@/components/ui';
import { formatFullDate, formatStartDate, todayKyivISO } from '@/lib/date';

/** A row at the floor of the record has no date of its own: the seed. */
const FROM_THE_START = 'від початку обліку';

/** The task as the card names its norm. */
const NORM_TASK_LABEL: Record<NormTask, string> = {
    soldering: 'паяння',
    welding: 'зварювання',
    assembly: 'збирання',
    testing: 'ВТК',
};

interface NormSinceProps {
    /** Which norm this is, for the field's own label. */
    task: NormTask;
    /** Whether the number in the field differs from the stored one. */
    changed: boolean;
    /**
     * The ISO date the stored norm runs from; null for a row at the floor of the
     * record; undefined when the card has no row for it.
     */
    since: string | null | undefined;
    /** A correction a newer dated row shadows from today; null or absent when none. */
    correction?: NormCorrection | null;
    /** The date typed for the change; empty is today. */
    value: string;
    onChange: (iso: string) => void;
}

/** «виправлено: 20 з 29.10 по 31.10» — the shadowed correction, in the card's words. */
function correctionText(correction: NormCorrection): string {
    const norm = correction.norm === null ? 'не задана' : String(correction.norm);
    const from =
        correction.from === null ? FROM_THE_START : `з ${formatStartDate(correction.from)}`;
    return `виправлено: ${norm} ${from} по ${formatStartDate(correction.to)}`;
}

export function NormSince({ task, changed, since, correction, value, onChange }: NormSinceProps) {
    const today = todayKyivISO();
    if (!changed) {
        if (since === undefined) return null;
        return (
            <>
                <p className="mt-1 text-xs text-ink-muted">
                    {since === null ? FROM_THE_START : `діє з ${formatFullDate(since)}`}
                </p>
                {correction ? (
                    <p className="text-xs text-ink-muted">{correctionText(correction)}</p>
                ) : null}
            </>
        );
    }
    const chosen = value || today;
    return (
        <div className="mt-2">
            <Input
                label={`Нова норма ${NORM_TASK_LABEL[task]} діє з`}
                type="date"
                inputSize="sm"
                max={today}
                value={chosen}
                onChange={(e) => onChange(e.target.value)}
                hint={
                    chosen < today
                        ? 'Виправлення заднім числом: дні з цієї дати перерахуються за новою нормою, раніші — ні'
                        : 'З сьогодні; минулі дні рахуються за старою нормою'
                }
            />
        </div>
    );
}

interface NormHistoryProps {
    history: BatteryNorms['history'];
}

/** «18.10.2026 14:05» from the server's ISO time, in the plant's zone. */
function setAtText(iso: string): string {
    const when = new Date(iso);
    if (Number.isNaN(when.getTime())) return iso;
    return new Intl.DateTimeFormat('uk-UA', {
        timeZone: 'Europe/Kyiv',
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
    }).format(when);
}

export function NormHistory({ history }: NormHistoryProps) {
    if (history.length === 0) return null;
    return (
        <details className="text-xs text-ink">
            <summary className="cursor-pointer text-ink-muted">
                Історія норм ({history.length})
            </summary>
            <ul className="mt-2 flex flex-col gap-1">
                {history.map((row) => (
                    <li key={row.id}>
                        {row.valid_from === null
                            ? FROM_THE_START
                            : `з ${formatFullDate(row.valid_from)}`}{' '}
                        — норма {NORM_TASK_LABEL[row.task]}{' '}
                        <span className="font-semibold">
                            {row.norm === null ? 'не задана' : `${row.norm} шт.`}
                        </span>
                        {` · ${row.set_by_name} · ${setAtText(row.set_at)}`}
                        {row.note ? ` (${row.note})` : ''}
                    </li>
                ))}
            </ul>
        </details>
    );
}
