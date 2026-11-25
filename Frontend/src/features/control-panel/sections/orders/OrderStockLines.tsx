import type { StockAnswer, StockLine } from '@/api/orders.api';

import { amount } from './amount';
import { PHONE, useMedia } from './form/useMedia';

const SENTENCE_TONE: Record<StockAnswer['status'], string> = {
    ok: 'border-success/30 bg-success/10',
    short: 'border-danger/30 bg-danger/10',
    unknown: 'border-warning/30 bg-warning/10',
};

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
 * with its word.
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
    const phone = useMedia(PHONE);
    const showWrittenOff = withWrittenOff && answer.lines.some((line) => line.written_off > 0);
    return (
        <div className="flex flex-col gap-3">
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
                            <span className="text-sm text-ink-muted tabular-nums">
                                {[
                                    `Потрібно ${amount(line.needed, line.unit)}`,
                                    ...(showWrittenOff
                                        ? [
                                              `Списано за сканами ${amount(line.written_off, line.unit)}`,
                                          ]
                                        : []),
                                    `На складі ${amount(line.in_stock, line.unit)}`,
                                    `Іншим замовленням ${amount(line.reserved, line.unit)}`,
                                ].join(' · ')}
                                {line.short > 0 && (
                                    <>
                                        {' · '}
                                        <span className="font-semibold text-danger">
                                            Не вистачає {amount(line.short, line.unit)}
                                        </span>
                                    </>
                                )}
                            </span>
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
                                    <td className="px-2 py-2 text-right text-ink">
                                        {amount(line.needed, line.unit)}
                                    </td>
                                    {showWrittenOff && (
                                        <td className="px-2 py-2 text-right text-ink">
                                            {amount(line.written_off, line.unit)}
                                        </td>
                                    )}
                                    <td className="px-2 py-2 text-right text-ink">
                                        {amount(line.in_stock, line.unit)}
                                    </td>
                                    <td className="px-2 py-2 text-right text-ink">
                                        {amount(line.reserved, line.unit)}
                                    </td>
                                    <td
                                        className={`px-2 py-2 text-right ${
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
            <p className="m-0 text-xs text-ink-muted">
                Залишки — з обліку «Склад»: прихід там записують вручну, а списання за сканами ще
                вимкнене. Відповідь точна настільки, наскільки точний цей облік.
            </p>
        </div>
    );
}
