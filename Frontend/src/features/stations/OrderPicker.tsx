import { catalogThumbUrl } from '@/api/catalog.api';
import type { StationOrder, StationOrderItem } from '@/api/production.api';
import { count, dayMonth } from './runSubject';
import { CHOICE_BASE, CHOICE_OFF, CHOICE_ON } from './stationStyles';

interface OrderPickerProps {
    orders: StationOrder[];
    /** The `RunSubject.key` on the card now, so its row reads as chosen. */
    selectedKey: string | null;
    onPick: (order: StationOrder, item: StationOrderItem) => void;
}

/**
 * The orders in work, due first, as the assembly table picks from them
 * («У-4», 02.10.2026: «заказ → батарея, если их несколько → печать»).
 *
 * Every item is its own button, so an order of one article is one tap and an
 * order of three is the article list the owner described. The stock sentence
 * is a warning and never a block: the foreman decides whether the bench waits
 * for strip, not this screen.
 */
export default function OrderPicker({ orders, selectedKey, onPick }: OrderPickerProps) {
    return (
        <ul className="flex flex-col gap-3" aria-label="Замовлення в роботі">
            {orders.map((order) => (
                <li
                    key={order.id}
                    className="flex flex-col gap-3 rounded-2xl border border-line bg-surface p-4"
                >
                    <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                        <p className="text-2xl font-semibold text-ink">
                            {`Замовлення № ${order.id}`}
                            <span className="ml-3 text-lg font-normal text-ink-muted">
                                {order.customer}
                                {order.external_number ? ` · їхній № ${order.external_number}` : ''}
                            </span>
                        </p>
                        {order.due_date && (
                            <span className="text-lg text-ink-muted">{`до ${dayMonth(order.due_date)}`}</span>
                        )}
                    </div>
                    {order.stock?.status === 'short' && order.stock.sentence && (
                        <p className="text-lg text-warning">{order.stock.sentence}</p>
                    )}
                    <ul className="flex flex-col gap-2">
                        {order.items.map((item) => {
                            const key = `order:${order.id}:${item.battery_id}`;
                            const thumb = catalogThumbUrl(
                                'battery',
                                item.battery_id,
                                item.battery?.media,
                            );
                            const chosen = key === selectedKey;
                            return (
                                <li key={item.battery_id}>
                                    <button
                                        type="button"
                                        aria-pressed={chosen}
                                        className={`${CHOICE_BASE} flex w-full items-center gap-4 ${chosen ? CHOICE_ON : CHOICE_OFF}`}
                                        onClick={() => onPick(order, item)}
                                    >
                                        {thumb ? (
                                            <img
                                                src={thumb}
                                                alt=""
                                                className="h-14 w-14 shrink-0 rounded-lg border border-line bg-canvas object-cover"
                                            />
                                        ) : null}
                                        <span className="min-w-0 flex-1 break-words text-ink">
                                            {item.article}
                                        </span>
                                        <span className="shrink-0 text-lg font-normal tnum text-ink-muted">
                                            {`залишилось ${count(item.remaining)} з ${count(item.quantity)}`}
                                        </span>
                                    </button>
                                </li>
                            );
                        })}
                    </ul>
                </li>
            ))}
        </ul>
    );
}
