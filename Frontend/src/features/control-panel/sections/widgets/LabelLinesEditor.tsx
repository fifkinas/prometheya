import { ArrowDown, ArrowUp, Plus, Trash2 } from 'lucide-react';

import { Button, Input } from '@/components/ui';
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

export default function LabelLinesEditor({
    lines,
    onChange,
}: {
    lines: BatteryLabelLine[];
    onChange: (next: BatteryLabelLine[]) => void;
}) {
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

    return (
        <div className="flex flex-col gap-2">
            <div className="flex items-baseline justify-between gap-2">
                <span className="text-sm font-semibold text-ink">Рядки великої наклейки</span>
                <span className="text-xs text-ink-muted">
                    Порожнє значення — рядок не друкується
                </span>
            </div>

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
