import { ArrowDown, ArrowUp, Plus, Trash2 } from 'lucide-react';

import { Button, Input } from '@/components/ui';
import { plural } from '@/lib/plural';
import type { BatteryLabelLine } from '@/api/director.api';

/**
 * The lines of a battery's big label: add, rename, reorder, delete.
 *
 * Entirely free-form on purpose. The five items on today's labels are what the
 * plant happens to print, not a schema, and the owner asked to be able to add
 * items — so they are offered by a button below and never imposed by the code.
 *
 * **An empty value means the line is not printed.** That is the whole of the
 * owner's «автоматически»: fill the field and it appears, clear it and the row
 * disappears from the label while the wording stays on the card. There is no
 * second setting to keep in step with it, and that is the point.
 */

// What the plant prints today. Offered when a card has no lines yet, and
// deliberately not exported: the moment another screen imports this list it
// stops being a suggestion and becomes the schema the owner asked not to have.
const SUGGESTED_LINES: BatteryLabelLine[] = [
    { label: 'Конфігурація', value: '' },
    { label: 'Ємність', value: '' },
    { label: 'Напруга', value: '' },
    { label: 'Струмовіддача', value: '' },
    { label: 'Елементи', value: '' },
];

/**
 * How many rows the 58×40 spec label holds — arithmetic off the roll, not a
 * guess, and the same measurement the server's one-line title limit (27) came from.
 *
 * `plan_label` shrinks the type until the block fits, so the ceiling is the
 * smallest step it will try. At multiplier 1 the roll is 40 mm × 8 dots less
 * two 2 mm margins = 288 dots of height; the title takes round(24 × 1.25) = 30,
 * the air under it round(30 × 0.4) = 12, and every row 30 more. 288 − 42 = 246,
 * and 246 / 30 = 8 rows with 6 dots to spare. The ninth raises
 * `LabelOverflowError` on the server, which is a refusal after the fact — so
 * the counter says so beside the rows while they are still being typed.
 *
 * Under a name that takes two lines («Ж-1e», 28.10.2026) the title costs one
 * row more and seven fit; the card's own note under the article field
 * (`TitleFitNotes`) says which, in the server's count.
 */
const LINES_FIT = 8;

interface LabelLinesEditorProps {
    lines: BatteryLabelLine[];
    onChange: (next: BatteryLabelLine[]) => void;
    /**
     * What the constructor would write, for the «Підставити з конструктора»
     * button — a SUGGESTION and never a computation (owner, 05.09.2026).
     *
     * The rows it writes are ordinary editable rows from that moment on:
     * nothing is derived at print time, nothing is stored as derived, and a
     * cell's capacity corrected in the directory next month does not silently
     * restate what is already on a pallet.
     */
    derived?: BatteryLabelLine[] | undefined;
    /**
     * Why there is nothing to offer, in the words of what would fix it.
     *
     * Shown instead of the button, and the button is not merely hidden: a
     * director who has seen it on one card and not on the next needs to be told
     * which cell is short of which measurement, not left to guess.
     */
    derivedDisabledReason?: string | undefined;
}

export default function LabelLinesEditor({
    lines,
    onChange,
    derived,
    derivedDisabledReason,
}: LabelLinesEditorProps) {
    const replace = (index: number, patch: Partial<BatteryLabelLine>) =>
        onChange(lines.map((line, i) => (i === index ? { ...line, ...patch } : line)));

    const move = (index: number, delta: number) => {
        const target = index + delta;
        if (target < 0 || target >= lines.length) return;
        const next = [...lines];
        const [moved] = next.splice(index, 1);
        if (moved) next.splice(target, 0, moved);
        onChange(next);
    };

    /**
     * Write the suggestion into the rows, without overwriting anybody's typing.
     *
     * A row whose wording already matches keeps the value it has — the button
     * fills the empty ones and appends what is missing. Pressing it twice
     * therefore changes nothing the second time, and a director who corrected
     * «10,8 В» to «10,8В» by hand does not lose that correction to a stray
     * click.
     */
    const fillFromConstructor = (suggestion: BatteryLabelLine[]) => {
        const next = lines.map((line) => ({ ...line }));
        for (const row of suggestion) {
            const existing = next.find((line) => line.label.trim() === row.label);
            if (!existing) next.push({ ...row });
            else if (!existing.value.trim()) existing.value = row.value;
        }
        onChange(next);
    };

    // What will actually come off the roll: the renderer drops every row whose
    // caption or value is empty (`rows_from_pairs`), so a card with nine rows of
    // which two are blank prints seven and fits.
    const printed = lines.filter((line) => line.label.trim() && line.value.trim()).length;

    return (
        <div className="flex flex-col gap-2">
            <div className="flex items-baseline justify-between gap-2">
                <span className="text-sm font-semibold text-ink">Рядки великої наклейки</span>
                <span className="text-xs text-ink-muted">
                    Порожнє значення - рядок не друкується
                </span>
            </div>

            {(derived !== undefined || derivedDisabledReason !== undefined) && (
                <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                    <Button
                        variant="secondary"
                        size="sm"
                        type="button"
                        disabled={derived === undefined || derived.length === 0}
                        onClick={() => derived && fillFromConstructor(derived)}
                    >
                        Підставити з конструктора
                    </Button>
                    {derivedDisabledReason !== undefined && (
                        <span className="text-xs text-warning">{derivedDisabledReason}</span>
                    )}
                </div>
            )}

            <span
                className={`text-xs ${printed > LINES_FIT ? 'font-semibold text-danger' : 'text-ink-muted'}`}
            >
                {plural(printed, 'Друкується', 'Друкуються', 'Друкується')} {printed}{' '}
                {plural(printed, 'рядок', 'рядки', 'рядків')}, вміщується {LINES_FIT}
            </span>

            {lines.length === 0 && (
                <div className="flex flex-col items-start gap-2 rounded-lg border border-line bg-surface-raised p-3">
                    <span className="text-sm text-ink-muted">
                        Рядків ще немає. Можна почати з тих, що на нинішніх наклейках.
                    </span>
                    <Button
                        variant="secondary"
                        size="sm"
                        type="button"
                        onClick={() => onChange(SUGGESTED_LINES.map((line) => ({ ...line })))}
                    >
                        Підставити стандартні пункти
                    </Button>
                </div>
            )}

            {lines.map((line, index) => (
                // The index is the key because these rows have no identity of
                // their own until they are saved, and two of them may legally
                // carry the same wording while one is being retyped.
                <div key={index} className="flex items-end gap-2">
                    <Input
                        {...(index === 0 ? { label: 'Підпис' } : {})}
                        inputSize="sm"
                        className="min-w-0 flex-1"
                        value={line.label}
                        onChange={(e) => replace(index, { label: e.target.value })}
                        placeholder="Ємність"
                    />
                    <Input
                        {...(index === 0 ? { label: 'Значення' } : {})}
                        inputSize="sm"
                        className="min-w-0 flex-1"
                        value={line.value}
                        onChange={(e) => replace(index, { value: e.target.value })}
                        placeholder="15 Ah"
                    />
                    <div className="flex shrink-0 gap-1 pb-1">
                        <Button
                            variant="ghost"
                            size="sm"
                            type="button"
                            aria-label={`Підняти «${line.label || 'рядок'}»`}
                            disabled={index === 0}
                            onClick={() => move(index, -1)}
                        >
                            <ArrowUp size={14} aria-hidden="true" />
                        </Button>
                        <Button
                            variant="ghost"
                            size="sm"
                            type="button"
                            aria-label={`Опустити «${line.label || 'рядок'}»`}
                            disabled={index === lines.length - 1}
                            onClick={() => move(index, 1)}
                        >
                            <ArrowDown size={14} aria-hidden="true" />
                        </Button>
                        <Button
                            variant="ghost"
                            size="sm"
                            type="button"
                            aria-label={`Видалити «${line.label || 'рядок'}»`}
                            onClick={() => onChange(lines.filter((_, i) => i !== index))}
                        >
                            <Trash2 size={14} aria-hidden="true" />
                        </Button>
                    </div>
                </div>
            ))}

            <Button
                variant="secondary"
                size="sm"
                type="button"
                className="self-start"
                onClick={() => onChange([...lines, { label: '', value: '' }])}
            >
                <Plus size={14} aria-hidden="true" />
                Додати рядок
            </Button>
        </div>
    );
}
