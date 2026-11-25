import { useLayoutEffect, useRef, useState, type RefObject } from 'react';

import type { StockAnswer, StockLine } from '@/api/orders.api';
import { DotRow } from '@/components/ui';

import { amount } from './amount';
import { PHONE, useMedia } from './form/useMedia';

const SENTENCE_TONE: Record<StockAnswer['status'], string> = {
    ok: 'border-success/30 bg-success/10',
    short: 'border-danger/30 bg-danger/10',
    unknown: 'border-warning/30 bg-warning/10',
};

/** Narrower than this, five numeric columns push the shortage out of sight. */
const TABLE_MIN_PX = 480;

/**
 * Whether the box itself is narrower than `limit` — not the window: the form
 * draws this beside the lines at 1 280 px and up, in a column a third of the
 * page wide. Without `ResizeObserver` (jsdom) the box counts as wide.
 */
function useNarrowBox(ref: RefObject<HTMLElement | null>, limit: number): boolean {
    const [narrow, setNarrow] = useState(false);
    useLayoutEffect(() => {
        const box = ref.current;
        if (!box || typeof ResizeObserver === 'undefined') return undefined;
        const observer = new ResizeObserver(([entry]) => {
            setNarrow((entry?.contentRect.width ?? limit) < limit);
        });
        observer.observe(box);
        return () => observer.disconnect();
    }, [ref, limit]);
    return narrow;
}

/**
 * The stock answer for one order («У-6», 02.10.2026): the server's sentence,
 * then a row per component — needed, on the shelf, held by the other orders
 * in work, and what is missing. The short rows come first from the server and
 * carry their number in danger; nothing here recomputes a figure.
 *
 * `withWrittenOff` adds «Списано за сканами» on the order page, where the
 * order's own write-offs exist; a draft in the form has none. `withSentence`
 * is off where the caller already says the sentence above a folded table
 * (the order form, «У-9a» amendment C).
 *
 * Under 640 px it is never a table («У-9a» amendment C): five numeric columns
 * do not fit a phone, so each component is a block — its name whole on its own
 * line, then one wrapping line of labelled numbers, the shortage in danger
 * with its word. The same holds for any box narrower than 480 px — the
 * form's right column on a wide screen among them.
 */
export default function OrderStockLines({
    answer,
    withWrittenOff = false,
    withSentence = true,
}: {
    answer: StockAnswer;
    withWrittenOff?: boolean;
    withSentence?: boolean;
}) {
    const box = useRef<HTMLDivElement>(null);
    const narrowBox = useNarrowBox(box, TABLE_MIN_PX);
    const phone = useMedia(PHONE) || narrowBox;
    const showWrittenOff = withWrittenOff && answer.lines.some((line) => line.written_off > 0);
    return (
        <div ref={box} className="flex flex-col gap-3">
            {withSentence && (
                <p
                    className={`m-0 rounded-md border px-4 py-3 text-sm font-semibold text-ink ${SENTENCE_TONE[answer.status]}`}
                >
                    {answer.sentence}
                </p>
            )}
            {answer.lines.length > 0 && phone && (
                <ul aria-label="Комплектуючі" className="m-0 flex list-none flex-col p-0">
                    {answer.lines.map((line: StockLine) => (
                        <li
                            key={line.material_id}
                            className="flex flex-col gap-0.5 border-b border-line py-2 last:border-b-0"
                        >
                            <span className="text-sm font-semibold text-ink">{line.name}</span>
                            {/* A labelled number is one group: the line wraps between
                                groups, never inside one, and a «·» stands only between two
                                groups on the same line (`DotRow`). */}
                            <DotRow
                                className="text-sm text-ink-muted tabular-nums"
                                items={[
                                    {
                                        key: 'needed',
                                        node: (
                                            <span>Потрібно {amount(line.needed, line.unit)}</span>
                                        ),
                                    },
                                    ...(showWrittenOff
                                        ? [
                                              {
                                                  key: 'written',
                                                  node: (
                                                      <span>
                                                          Списано за сканами{' '}
                                                          {amount(line.written_off, line.unit)}
                                                      </span>
                                                  ),
                                              },
                                          ]
                                        : []),
                                    {
                                        key: 'stock',
                                        node: (
                                            <span>
                                                На складі {amount(line.in_stock, line.unit)}
                                            </span>
                                        ),
                                    },
                                    {
                                        key: 'reserved',
                                        node: (
                                            <span>
                                                Іншим замовленням {amount(line.reserved, line.unit)}
                                            </span>
                                        ),
                                    },
                                    ...(line.short > 0
                                        ? [
                                              {
                                                  key: 'short',
                                                  node: (
                                                      <span className="font-semibold text-danger">
                                                          Не вистачає{' '}
                                                          {amount(line.short, line.unit)}
                                                      </span>
                                                  ),
                                              },
                                          ]
                                        : []),
                                ]}
                            />
                        </li>
                    ))}
                </ul>
            )}
            {answer.lines.length > 0 && !phone && (
                <div className="overflow-x-auto">
                    <table className="w-full border-collapse text-sm tabular-nums">
                        <thead>
                            <tr className="border-b border-line text-left text-ink-muted">
                                <th scope="col" className="py-2 pr-4 font-semibold">
                                    Комплектуюча
                                </th>
                                <th scope="col" className="px-2 py-2 text-right font-semibold">
                                    Потрібно
                                </th>
                                {showWrittenOff && (
                                    <th scope="col" className="px-2 py-2 text-right font-semibold">
                                        Списано за сканами
                                    </th>
                                )}
                                <th scope="col" className="px-2 py-2 text-right font-semibold">
                                    На складі
                                </th>
                                <th scope="col" className="px-2 py-2 text-right font-semibold">
                                    Потрібно іншим замовленням
                                </th>
                                <th scope="col" className="px-2 py-2 text-right font-semibold">
                                    Не вистачає
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            {answer.lines.map((line: StockLine) => (
                                <tr key={line.material_id} className="border-b border-line">
                                    <th scope="row" className="py-2 pr-4 text-left font-normal">
                                        <span className="font-semibold text-ink">{line.name}</span>
                                    </th>
                                    <td className="whitespace-nowrap px-2 py-2 text-right text-ink">
                                        {amount(line.needed, line.unit)}
                                    </td>
                                    {showWrittenOff && (
                                        <td className="whitespace-nowrap px-2 py-2 text-right text-ink">
                                            {amount(line.written_off, line.unit)}
                                        </td>
                                    )}
                                    <td className="whitespace-nowrap px-2 py-2 text-right text-ink">
                                        {amount(line.in_stock, line.unit)}
                                    </td>
                                    <td className="whitespace-nowrap px-2 py-2 text-right text-ink">
                                        {amount(line.reserved, line.unit)}
                                    </td>
                                    <td
                                        className={`whitespace-nowrap px-2 py-2 text-right ${
                                            line.short > 0
                                                ? 'font-semibold text-danger'
                                                : 'text-ink-muted'
                                        }`}
                                    >
                                        {line.short > 0 ? amount(line.short, line.unit) : '—'}
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}
            <p className="m-0 text-[13px] text-ink-muted sm:text-xs">
                Залишки — з обліку «Склад»: прихід там записують вручну, а списання за сканами ще
                вимкнене. Відповідь точна настільки, наскільки точний цей облік.
            </p>
        </div>
    );
}
