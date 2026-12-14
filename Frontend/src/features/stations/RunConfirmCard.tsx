import { useState } from 'react';
import { createPortal } from 'react-dom';
import { Check } from 'lucide-react';

import type { StationKind } from '@/api/production.api';
import FitWarning from '@/features/production/FitWarning';

import BatteryPreview from './BatteryPreview';
import { articleTitle } from './scanTileParts';
import {
    checkRows,
    count,
    defaultQuantity,
    labelsAfterVerb,
    MAX_UNITS,
    pointsWord,
    type RunSubject,
} from './runSubject';
import { StationButton } from './StationButton';
import { CHOICE_BASE, CHOICE_OFF, STATION_SCROLL } from './stationStyles';
import type { WedgeScanner } from './useWedgeScanner';

/** A ticked check row: S2's `.check.on` — the ok green, faint fill, half-strength line. */
const TICKED = 'border-batch-ok/55 bg-batch-ok/10 text-ink';

/**
 * The card's body as a grid («НЛ-3a», 28.11.2026; «Р-27t», P-178, 03.12.2026).
 *
 * The check rows are never scrolled and never cut. The row they stand in is
 * `minmax(min-content, 1fr)` and the picture's cell has size containment, so
 * it asks for no height of its own: the row is as tall as the ticks need and
 * the picture gets what is left. What gives way on a short screen, in order:
 *
 * 1. the picture. It shrinks, and the quantity moves under it (`st-short`), so
 *    the ticks have the whole right side. Where the cell is under 112 px the
 *    picture leaves and the controls have its place;
 * 2. the printer's long notice (`PrinterNotReadyNotice`): one line in the strip;
 *    and the last run's tiles under the card (`BatchPanel`): their heading stays;
 * 3. the gaps (`st-tight`: 660 px tall or less, or a 4:3 and 5:4 screen). The
 *    floor is 4 px between two rows, inside the card's edge and under it, and
 *    48 px for the row, «−» and «+», the least the station gives a gloved
 *    finger to press a number or a tick with.
 *
 * The body itself scrolls, as one box and with the drawn scrollbar, only when
 * the floor is not enough: a screen shorter than 560 px. The ticks never
 * scroll alone, which is what the pilot tablet did on 02.12.2026.
 */
const BODY = [
    'grid flex-1 grid-cols-[minmax(0,2fr)_minmax(0,3fr)] grid-rows-[minmax(min-content,1fr)_auto] gap-[2vmin] p-[2vmin]',
    "[grid-template-areas:'pic_checks'_'pic_qty'] st-short:[grid-template-areas:'pic_checks'_'qty_checks']",
    // From 1200 px the halves are equal there: the quantity and «Ні, інший виріб» share one line.
    'min-[1200px]:st-short:grid-cols-2',
    'st-tight:gap-x-[12px] st-tight:gap-y-[4px] st-tight:py-[4px]',
    // «Р-27x»: in landscape the halves are equal at any width, so the quantity
    // and «Ні, інший виріб» share one line and the picture has the height of two.
    'landscape:st-short:grid-cols-[minmax(0,13fr)_minmax(0,12fr)]',
    // The scrollbar's 12 px gutter is taken out of the padding, not out of the rows.
    'pr-[max(0px,calc(2vmin-12px))]',
    STATION_SCROLL,
].join(' ');

const STEP =
    'grid size-[clamp(48px,7vmin,72px)] st-tight:size-[48px] shrink-0 place-items-center rounded-full border-2 border-line-strong bg-surface text-st-header font-bold text-ink active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-40';
const QUANTITY =
    'h-[clamp(48px,7vmin,72px)] st-tight:h-[48px] w-[5ch] st-tight:w-[4ch] rounded-md border-2 border-line-strong bg-surface text-center text-st-title font-bold tnum text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent aria-[invalid=true]:border-danger';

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
    /**
     * The station's actions row («СК-17»): the print button is drawn there,
     * beside «Брак», while the card keeps the ticks and the quantity. Null or
     * absent, the card draws the button itself.
     */
    printSlot?: HTMLElement | null | undefined;
    /** The table's stage: the article's model opens in its view («Р-25g-c»). */
    stage?: StationKind | null | undefined;
    /**
     * «ДР-7»: the plant's «Скільки етикеток пропонувати спочатку», from the
     * station's orders read; absent, a run by order opens with 10.
     */
    defaultRun?: number | null | undefined;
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
 * ticks never carry over from the article before. Since «У-8» (16.11.2026) a
 * run by order cannot ask for more than the order still needs: the plus stops
 * there, and a larger number typed in holds the button and says why — the
 * server refuses it all the same.
 *
 * Since «СК-17» (29.10.2026) the card is part of the one screen: the article
 * over the body (`BODY`), and the print button in the station's actions row.
 */
export default function RunConfirmCard({
    subject,
    printing,
    error,
    onPrint,
    onDismiss,
    fieldKeyDown,
    printSlot = null,
    stage = null,
    defaultRun = null,
}: RunConfirmCardProps) {
    const rows = checkRows(subject);
    // Keyed by the row's own words, not its place: a poll that brings the
    // card's photo mid-pick adds a row, and that new row must arrive unticked.
    const [ticked, setTicked] = useState<ReadonlySet<string>>(() => new Set());
    const [quantityText, setQuantityText] = useState(() =>
        String(defaultQuantity(subject, defaultRun)),
    );

    const quantity = /^\d+$/.test(quantityText) ? Number(quantityText) : Number.NaN;
    // «У-8»: by order, the run is held to what the order still needs.
    const ceiling = subject.order ? Math.min(subject.order.remaining, MAX_UNITS) : MAX_UNITS;
    const overOrder =
        subject.order !== null && Number.isInteger(quantity) && quantity > subject.order.remaining;
    const tooMany = !overOrder && Number.isInteger(quantity) && quantity > MAX_UNITS;
    const quantityValid =
        Number.isInteger(quantity) && quantity >= 1 && quantity <= MAX_UNITS && !overOrder;
    const unticked = rows.filter((row) => !ticked.has(row)).length;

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

    const ready = quantityValid && unticked === 0;
    const title = articleTitle(subject.name);
    const printButton = (
        <StationButton
            // «Р-27»: S2's orange once the card is ticked; grey until then.
            tone={ready ? 'primary' : 'outline'}
            disabled={!ready}
            isLoading={printing}
            onClick={() => onPrint(quantity)}
        >
            {quantityValid
                ? `Друкувати ${quantity} ${labelsAfterVerb(quantity)}`
                : 'Друкувати етикетки'}
        </StationButton>
    );

    return (
        <div
            data-run-confirm=""
            className="flex h-full min-h-0 flex-col overflow-hidden rounded-lg border border-line bg-surface"
        >
            {/* «Р-27»: the article band of S2 — the article large on its own
                colour, the revision beside it — and the order under it. */}
            <div
                data-testid="run-article-band"
                className={`flex min-w-0 shrink-0 items-baseline gap-[2vmin] px-[2.4vmin] py-[1.1vmin] st-tight:py-[3px] ${
                    subject.color ? '' : 'bg-surface-raised text-ink'
                }`}
                style={
                    subject.color
                        ? { backgroundColor: subject.color.bg, color: subject.color.fg }
                        : undefined
                }
            >
                <h2 className="line-clamp-2 min-w-0 break-words text-st-battery font-bold tracking-tight">
                    {title.base}
                </h2>
                {title.revision && (
                    <span className="shrink-0 text-st-body font-semibold whitespace-nowrap">
                        {`рев. ${title.revision}`}
                    </span>
                )}
            </div>
            {(subject.order || (subject.displayName && subject.displayName !== subject.name)) && (
                <p className="flex shrink-0 flex-wrap gap-x-[2vmin] px-[2.4vmin] pt-[1vmin] text-st-body text-ink st-tight:pt-[2px]">
                    {subject.order && (
                        <span>
                            {`Замовлення № ${subject.order.id} · залишилось ${count(subject.order.remaining)}`}
                        </span>
                    )}
                    {subject.displayName && subject.displayName !== subject.name && (
                        <span className="text-ink-muted">{subject.displayName}</span>
                    )}
                </p>
            )}
            {/* A worker must press every check row before «Друкувати» lights,
                so the rows are the part that never gives way: `BODY` says what
                does, and in which order. */}
            <div className={BODY}>
                <div className="min-h-0 min-w-0 [container-type:size] [grid-area:pic]">
                    <div className="hidden h-full [@container(min-height:112px)]:block">
                        <BatteryPreview
                            batteryId={subject.batteryId}
                            name={subject.name}
                            media={subject.media}
                            sayWhenNone
                            fill
                            stage={stage}
                        />
                    </div>
                </div>

                <div
                    data-testid="run-checks"
                    className="flex min-w-0 flex-col gap-[0.8vmin] [grid-area:checks] st-tight:gap-[4px]"
                >
                    <fieldset className="flex shrink-0 flex-col gap-[1vmin] st-tight:gap-[4px]">
                        <legend className="overline mb-[1vmin] st-tight:mb-[4px]">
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
                                    // «Р-27»: a ticked row is S2's green; the yellow stays the focus ring's.
                                    className={`${CHOICE_BASE} flex shrink-0 items-center gap-3 st-tight:min-h-[48px] st-tight:py-1 ${on ? TICKED : CHOICE_OFF}`}
                                    onClick={() => toggle(row)}
                                >
                                    <span
                                        aria-hidden="true"
                                        className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-sm border-2 ${
                                            on
                                                ? 'border-batch-ok bg-batch-ok text-on-batch-ok'
                                                : 'border-line-strong bg-surface'
                                        }`}
                                    >
                                        {on && <Check className="h-5 w-5" strokeWidth={3} />}
                                    </span>
                                    <span className="text-ink">{row}</span>
                                </button>
                            );
                        })}
                        {unticked > 0 && (
                            <p className="text-st-body text-ink-muted">
                                {`Підтвердіть ${unticked} ${pointsWord(unticked)} вище`}
                            </p>
                        )}
                    </fieldset>
                    {/* «НЛ-3a»: one short line under the ticks, never over them. */}
                    <FitWarning
                        text={subject.fitWarning}
                        size="station"
                        className="shrink-0 st-tight:py-0 st-tight:leading-[1.2]"
                    />
                </div>

                <div className="flex min-w-0 flex-col gap-[1.2vmin] self-end [grid-area:qty] st-tight:gap-[4px]">
                    {/* «ПГ-1»: the refusal is pinned with the controls, never
                        at the foot of a scroll box where its repair was the
                        part cut off (26.11.2026). It wraps whole. */}
                    {error && (
                        <p
                            role="alert"
                            className="shrink-0 break-words text-st-body font-semibold text-danger st-tight:leading-[1.2]"
                        >
                            {error}
                        </p>
                    )}

                    <div className="flex shrink-0 flex-col gap-[0.6vmin] border-t border-line pt-[1vmin] st-tight:gap-[2px] st-tight:pt-[2px]">
                        <label htmlFor="station-quantity" className="overline">
                            Кількість етикеток
                        </label>
                        <div className="flex flex-wrap items-center gap-[1.2vmin] st-tight:gap-[4px]">
                            <button
                                type="button"
                                aria-label="Менше на одну"
                                className={STEP}
                                disabled={!Number.isInteger(quantity) || quantity <= 1}
                                onClick={() => step(-1)}
                            >
                                −
                            </button>
                            <input
                                id="station-quantity"
                                inputMode="numeric"
                                autoComplete="off"
                                className={QUANTITY}
                                value={quantityText}
                                aria-invalid={tooMany || overOrder || undefined}
                                aria-describedby={
                                    tooMany || overOrder ? 'station-quantity-error' : undefined
                                }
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
                                className={STEP}
                                disabled={Number.isInteger(quantity) && quantity >= ceiling}
                                onClick={() => step(1)}
                            >
                                +
                            </button>
                            <span className="ml-auto flex flex-wrap gap-[1.2vmin]">
                                {/* The print button is the actions row's when the
                                    station gives it one, so the run is printed from
                                    the row every other action is in; on its own the
                                    card keeps it. */}
                                {printSlot ? createPortal(printButton, printSlot) : printButton}
                                <StationButton size="header" onClick={onDismiss}>
                                    Ні, інший виріб
                                </StationButton>
                            </span>
                        </div>
                        {(tooMany || overOrder) && (
                            <p
                                id="station-quantity-error"
                                role="alert"
                                className="text-st-body font-semibold text-danger"
                            >
                                {overOrder && subject.order
                                    ? `Замовленню потрібно ще ${count(subject.order.remaining)} — більше за ним не друкуємо.`
                                    : `Не більше ${MAX_UNITS} етикеток за раз.`}
                            </p>
                        )}
                    </div>
                </div>
            </div>
        </div>
    );
}
