import { useState, type KeyboardEvent } from 'react';
import { Check } from 'lucide-react';

import type { StationKind } from '@/api/production.api';
import FitWarning from '@/features/production/FitWarning';

import BatteryPreview from '../BatteryPreview';
import { count, defaultQuantity, MAX_UNITS, type RunSubject } from '../runSubject';
import type { WedgeScanner } from '../useWedgeScanner';
import { DeskButton } from './DeskButton';
import { confirmLeft, deskCheckRows, printWords } from './deskText';

interface DeskProductProps {
    subject: RunSubject;
    /** «Замовлення № 2, ВІМСАП, залишилось 18 317 з 20 500», when picked by an order. */
    orderLine: string | null;
    /** «Комірки від: …» (W6: moved here from the header). */
    cellsFrom: string | null;
    printing: boolean;
    /** The server's refusal of the last press, verbatim. */
    error: string | null;
    onPrint: (quantity: number) => void;
    onOther: () => void;
    fieldKeyDown?: WedgeScanner['fieldKeyDown'] | undefined;
    stage?: StationKind | null | undefined;
    defaultRun?: number | null | undefined;
}

/**
 * «Р-27w-1» (P-217 W6, pictures 03 and 03b): the product the person picked.
 * The article on its colour, the order under it, the picture (a press opens
 * it on the whole screen, «Р-27x») beside today's ticks - still a condition
 * of the print - and the bottom row: «Інший виріб», the count, the print.
 *
 * Mounted afresh for every pick (keyed by the caller), so ticks never carry
 * over from the article before. By order the count stops at what the order
 * still needs, as the server does.
 */
export default function DeskProduct({
    subject,
    orderLine,
    cellsFrom,
    printing,
    error,
    onPrint,
    onOther,
    fieldKeyDown,
    stage = null,
    defaultRun = null,
}: DeskProductProps) {
    const rows = deskCheckRows(subject);
    const [ticked, setTicked] = useState<ReadonlySet<string>>(() => new Set());
    const [quantityText, setQuantityText] = useState(() =>
        String(defaultQuantity(subject, defaultRun)),
    );

    const quantity = /^\d+$/.test(quantityText) ? Number(quantityText) : Number.NaN;
    const ceiling = subject.order ? Math.min(subject.order.remaining, MAX_UNITS) : MAX_UNITS;
    const overOrder =
        subject.order !== null && Number.isInteger(quantity) && quantity > subject.order.remaining;
    const tooMany = !overOrder && Number.isInteger(quantity) && quantity > MAX_UNITS;
    const quantityValid =
        Number.isInteger(quantity) && quantity >= 1 && quantity <= MAX_UNITS && !overOrder;
    const unticked = rows.filter((row) => !ticked.has(row)).length;
    const ready = quantityValid && unticked === 0;

    const step = (delta: number) => {
        const base = Number.isInteger(quantity) ? quantity : 1;
        setQuantityText(String(Math.min(ceiling, Math.max(1, base + delta))));
    };
    const toggle = (row: string) =>
        setTicked((prev) => {
            const next = new Set(prev);
            if (next.has(row)) next.delete(row);
            else next.add(row);
            return next;
        });

    const quantityProblem =
        overOrder && subject.order
            ? `Замовленню потрібно ще ${count(subject.order.remaining)}, більше за ним не друкуємо.`
            : tooMany
              ? `Не більше ${MAX_UNITS} етикеток за раз.`
              : null;

    return (
        <div data-run-confirm="" className="flex min-h-0 flex-1 flex-col gap-[1.33vmin]">
            <div
                data-testid="run-article-band"
                data-tint=""
                className={`flex h-[clamp(64px,12vmin,120px)] shrink-0 items-center overflow-hidden rounded-xl px-[3.33vmin] ${
                    subject.color ? '' : 'bg-surface-raised text-ink'
                }`}
                style={
                    subject.color
                        ? { backgroundColor: subject.color.bg, color: subject.color.fg }
                        : undefined
                }
            >
                <h2
                    className={`min-w-0 truncate font-bold ${
                        subject.name.length > 26 ? 'text-dk-title' : 'text-dk-band'
                    }`}
                    title={subject.name}
                >
                    {subject.name}
                </h2>
            </div>
            {(orderLine || cellsFrom) && (
                <p className="flex shrink-0 flex-wrap gap-x-[3vmin] text-dk-body text-ink-muted">
                    {orderLine && <span>{orderLine}</span>}
                    {cellsFrom && (
                        <span>
                            {'Комірки від: '}
                            <span className="font-semibold text-ink">{cellsFrom}</span>
                        </span>
                    )}
                </p>
            )}

            <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,0.8fr)_minmax(0,1fr)] gap-[3vmin]">
                <div className="min-h-0 min-w-0">
                    <BatteryPreview
                        batteryId={subject.batteryId}
                        name={subject.name}
                        media={subject.media}
                        sayWhenNone
                        fill
                        stage={stage}
                    />
                </div>
                <div data-testid="run-checks" className="flex min-h-0 min-w-0 flex-col gap-[1vmin]">
                    <fieldset className="flex shrink-0 flex-col gap-[1vmin]">
                        <legend className="mb-[1vmin] text-dk-body text-ink-muted">
                            Звірте з тим, що на столі
                        </legend>
                        {rows.map((row) => {
                            const on = ticked.has(row);
                            return (
                                <button
                                    key={row}
                                    type="button"
                                    role="checkbox"
                                    aria-checked={on}
                                    onClick={() => toggle(row)}
                                    className="flex min-h-dk-check shrink-0 items-center gap-[2vmin] rounded-xl text-left text-dk-head font-semibold text-ink"
                                >
                                    <span
                                        aria-hidden="true"
                                        className={`flex size-[clamp(30px,5.66vmin,52px)] shrink-0 items-center justify-center rounded-lg border-2 ${
                                            on
                                                ? 'border-batch-ok bg-batch-ok text-on-batch-ok'
                                                : 'border-line-strong bg-surface'
                                        }`}
                                    >
                                        {on && <Check className="size-[70%]" strokeWidth={3} />}
                                    </span>
                                    <span className="min-w-0 [overflow-wrap:anywhere]">{row}</span>
                                </button>
                            );
                        })}
                    </fieldset>
                    <FitWarning text={subject.fitWarning} size="station" className="shrink-0" />
                    {(error || quantityProblem) && (
                        <p
                            role="alert"
                            id="station-quantity-error"
                            className="shrink-0 break-words text-dk-body font-semibold text-danger"
                        >
                            {error ?? quantityProblem}
                        </p>
                    )}
                </div>
            </div>

            <div className="flex shrink-0 items-stretch gap-[1.66vmin]">
                <DeskButton onClick={onOther}>Інший виріб</DeskButton>
                <div className="flex shrink-0 items-stretch overflow-hidden rounded-xl bg-surface-raised">
                    <label htmlFor="station-quantity" className="sr-only">
                        Кількість етикеток
                    </label>
                    <button
                        type="button"
                        aria-label="Менше на одну"
                        disabled={!Number.isInteger(quantity) || quantity <= 1}
                        onClick={() => step(-1)}
                        className="min-h-dk-action w-[clamp(52px,9.3vmin,88px)] text-dk-title font-semibold text-ink disabled:text-ink-subtle"
                    >
                        −
                    </button>
                    <input
                        id="station-quantity"
                        inputMode="numeric"
                        autoComplete="off"
                        value={quantityText}
                        aria-invalid={tooMany || overOrder || undefined}
                        aria-describedby={quantityProblem ? 'station-quantity-error' : undefined}
                        onChange={(e) =>
                            setQuantityText(e.target.value.replace(/\D/g, '').slice(0, 3))
                        }
                        onKeyDown={(e: KeyboardEvent<HTMLInputElement>) =>
                            fieldKeyDown?.(e, setQuantityText)
                        }
                        className="w-[clamp(56px,10vmin,96px)] border-y-2 border-transparent bg-transparent text-center text-dk-row font-bold tnum text-ink outline-none focus:border-accent"
                    />
                    <button
                        type="button"
                        aria-label="Більше на одну"
                        disabled={Number.isInteger(quantity) && quantity >= ceiling}
                        onClick={() => step(1)}
                        className="min-h-dk-action w-[clamp(52px,9.3vmin,88px)] text-dk-title font-semibold text-ink disabled:text-ink-subtle"
                    >
                        +
                    </button>
                </div>
                {ready ? (
                    <DeskButton tone="go" isLoading={printing} onClick={() => onPrint(quantity)}>
                        {printWords(quantity)}
                    </DeskButton>
                ) : (
                    <DeskButton tone="off" disabled>
                        {unticked > 0 ? confirmLeft(unticked) : 'Друкувати етикетки'}
                    </DeskButton>
                )}
            </div>
        </div>
    );
}
