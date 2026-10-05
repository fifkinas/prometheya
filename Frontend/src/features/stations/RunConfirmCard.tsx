import { useState } from 'react';
import { Check } from 'lucide-react';

import { Button, Card } from '@/components/ui';
import BatteryPreview from './BatteryPreview';
import {
    checkRows,
    count,
    defaultQuantity,
    labelsAfterVerb,
    MAX_UNITS,
    pointsWord,
    type RunSubject,
} from './runSubject';
import {
    CHOICE_BASE,
    CHOICE_OFF,
    CHOICE_ON,
    QUANTITY_INPUT,
    STEPPER_BUTTON,
} from './stationStyles';
import type { WedgeScanner } from './useWedgeScanner';

interface RunConfirmCardProps {
    subject: RunSubject;
    printing: boolean;
    /** The run's refusal in the server's words, or null. */
    error: string | null;
    onPrint: (quantity: number) => void;
    onDismiss: () => void;
    /**
     * The station's scanner, for the quantity field («СК-6»): a pack scanned
     * while the field holds the focus is a scan, and the quantity is put back.
     */
    fieldKeyDown?: WedgeScanner['fieldKeyDown'] | undefined;
}

/**
 * The confirmation before a run of labels («У-4», «У-4a», 02.10.2026).
 *
 * The owner asked for the model shown and the run confirmed, and confirmed
 * again («нажимает „Да, это“ и подтверждает и подтверждает»). Not a second
 * «Ви впевнені?» — two generic confirmations teach a hand to tap through
 * both — but one row per fact the card has, each
 * a thing the assembler can check with his eyes before he ticks it: the code
 * on the box of cells, the count of the holder, the look of the pack. A run
 * is picked a few times a day; three taps cost nothing there, and a wrong run
 * costs the whole run.
 *
 * The card is mounted afresh for every pick (its `key` is the pick), so the
 * ticks never carry over from the article before. A run over what the order
 * still needs is allowed — spares are part of a run — and the card says what
 * they are for.
 */
export default function RunConfirmCard({
    subject,
    printing,
    error,
    onPrint,
    onDismiss,
    fieldKeyDown,
}: RunConfirmCardProps) {
    const rows = checkRows(subject);
    // Keyed by the row's own words, not its place: a poll that brings the
    // card's photo mid-pick adds a row, and that new row must arrive unticked.
    const [ticked, setTicked] = useState<ReadonlySet<string>>(() => new Set());
    const [quantityText, setQuantityText] = useState(() => String(defaultQuantity(subject)));

    const quantity = /^\d+$/.test(quantityText) ? Number(quantityText) : Number.NaN;
    const quantityValid = Number.isInteger(quantity) && quantity >= 1 && quantity <= MAX_UNITS;
    const tooMany = Number.isInteger(quantity) && quantity > MAX_UNITS;
    const unticked = rows.filter((row) => !ticked.has(row)).length;
    const over = subject.order && quantityValid ? quantity - subject.order.remaining : 0;

    const step = (delta: number) => {
        const base = Number.isInteger(quantity) ? quantity : 1;
        setQuantityText(String(Math.min(MAX_UNITS, Math.max(1, base + delta))));
    };
    const toggle = (row: string) =>
        setTicked((prev) => {
            const next = new Set(prev);
            if (next.has(row)) next.delete(row);
            else next.add(row);
            return next;
        });

    return (
        <Card padding="lg" className="flex flex-col gap-5">
            <BatteryPreview
                batteryId={subject.batteryId}
                name={subject.name}
                media={subject.media}
                sayWhenNone
            />

            <div className="flex flex-col gap-1">
                <span className="overline">Артикул</span>
                <p className="break-words text-2xl font-semibold text-ink">{subject.name}</p>
                {subject.displayName && subject.displayName !== subject.name && (
                    <p className="text-lg text-ink-muted">{subject.displayName}</p>
                )}
                {subject.order && (
                    <p className="text-lg text-ink">
                        {`Замовлення № ${subject.order.id} · залишилось ${count(subject.order.remaining)}`}
                    </p>
                )}
            </div>

            <fieldset className="flex flex-col gap-2">
                <legend className="overline mb-2">Звірте з тим, що на столі</legend>
                {rows.map((row) => {
                    const on = ticked.has(row);
                    return (
                        <button
                            key={row}
                            type="button"
                            role="checkbox"
                            aria-checked={on}
                            className={`${CHOICE_BASE} flex items-center gap-3 ${on ? CHOICE_ON : CHOICE_OFF}`}
                            onClick={() => toggle(row)}
                        >
                            <span
                                aria-hidden="true"
                                className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border-2 ${
                                    on
                                        ? 'border-accent bg-accent text-on-accent'
                                        : 'border-line-strong bg-surface'
                                }`}
                            >
                                {on && <Check className="h-5 w-5" strokeWidth={3} />}
                            </span>
                            <span className="text-ink">{row}</span>
                        </button>
                    );
                })}
            </fieldset>

            <div className="flex flex-col gap-2">
                <label htmlFor="station-quantity" className="overline">
                    Кількість етикеток
                </label>
                <div className="flex items-center justify-center gap-3">
                    <button
                        type="button"
                        aria-label="Менше на одну"
                        className={STEPPER_BUTTON}
                        disabled={!Number.isInteger(quantity) || quantity <= 1}
                        onClick={() => step(-1)}
                    >
                        −
                    </button>
                    <input
                        id="station-quantity"
                        inputMode="numeric"
                        autoComplete="off"
                        className={QUANTITY_INPUT}
                        value={quantityText}
                        aria-invalid={tooMany || undefined}
                        aria-describedby={tooMany ? 'station-quantity-error' : undefined}
                        onChange={(e) =>
                            setQuantityText(e.target.value.replace(/\D/g, '').slice(0, 3))
                        }
                        // A field takes keys the document listener leaves
                        // alone, and a serial scanned here was typed into the
                        // quantity without a word until «СК-6».
                        onKeyDown={(e) => fieldKeyDown?.(e, setQuantityText)}
                    />
                    <button
                        type="button"
                        aria-label="Більше на одну"
                        className={STEPPER_BUTTON}
                        disabled={Number.isInteger(quantity) && quantity >= MAX_UNITS}
                        onClick={() => step(1)}
                    >
                        +
                    </button>
                </div>
                {tooMany && (
                    <p
                        id="station-quantity-error"
                        role="alert"
                        className="text-center text-base font-semibold text-danger"
                    >
                        {`Не більше ${MAX_UNITS} етикеток за раз.`}
                    </p>
                )}
                {over > 0 && (
                    <p className="text-center text-lg text-warning">
                        {`${count(over)} понад замовлення — на брак`}
                    </p>
                )}
            </div>

            <div className="flex flex-col gap-2">
                <Button
                    size="xl"
                    disabled={!quantityValid || unticked > 0}
                    isLoading={printing}
                    onClick={() => onPrint(quantity)}
                >
                    {quantityValid
                        ? `Друкувати ${quantity} ${labelsAfterVerb(quantity)}`
                        : 'Друкувати етикетки'}
                </Button>
                {unticked > 0 && (
                    <p className="text-center text-lg text-ink-muted">
                        {`Підтвердіть ${unticked} ${pointsWord(unticked)} вище`}
                    </p>
                )}
                <Button variant="secondary" size="lg" onClick={onDismiss}>
                    Ні, інший виріб
                </Button>
            </div>

            {error && (
                <p role="alert" className="text-lg font-semibold text-danger">
                    {error}
                </p>
            )}
        </Card>
    );
}
