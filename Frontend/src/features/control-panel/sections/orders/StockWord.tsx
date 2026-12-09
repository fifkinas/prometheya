import type { Order, StockAnswer } from '@/api/orders.api';
import { formatFullDate } from '@/lib/date';

/**
 * The stock in one line («У-6»): what is missing in danger until an arrival
 * covers it, the placer's «довеземо до» beside it. The list of shipped and
 * cancelled orders draws it on a row, the board «В роботі» («ЗВ-2») when an
 * order is opened.
 */
export function StockWord({
    order,
    stock,
}: {
    order: Pick<Order, 'shortage_eta'>;
    stock: StockAnswer;
}) {
    if (stock.status === 'ok') {
        return <span className="text-sm text-ink-muted">складу вистачає</span>;
    }
    if (stock.status === 'unknown') {
        return (
            <span className="text-sm text-warning">
                склад не перевірено: у картки виробу не заповнено комплектуючі
            </span>
        );
    }
    return (
        <span className="text-sm font-semibold text-danger">
            не вистачає: {stock.short_words}
            {order.shortage_eta && (
                <span className="font-normal text-ink-muted">
                    {' '}
                    · довеземо до {formatFullDate(order.shortage_eta)}
                </span>
            )}
        </span>
    );
}
