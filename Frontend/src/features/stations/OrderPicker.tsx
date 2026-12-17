import { Check } from 'lucide-react';

import { catalogThumbUrl } from '@/api/catalog.api';
import type { StationOrder, StationOrderItem } from '@/api/production.api';
import { OrderNo, OrderNos } from '@/features/control-panel/sections/orders/OrderNo';
import { count, dayMonth, hasPrintLeft } from './runSubject';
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
 * Every item with something left is its own button, so an order of one
 * article is one tap and an order of three is the article list the owner
 * described. The stock sentence is a warning and never a block: the foreman
 * decides whether the bench waits for strip, not this screen.
 *
 * Since «У-8» (16.11.2026) the print by an order stops at its quantity: an
 * article with nothing left is a line, not a button, and an order with every
 * article printed folds into one quiet line at the foot — it stays in work
 * until its last truck, but there is nothing in it for this table.
 */
export default function OrderPicker({ orders, selectedKey, onPick }: OrderPickerProps) {
    const open = orders.filter(hasPrintLeft);
    const printed = orders.filter((order) => !hasPrintLeft(order));
    return (
        <div className="flex flex-col gap-3">
            {open.length > 0 && (
                <ul className="flex flex-col gap-3" aria-label="Замовлення в роботі">
                    {open.map((order) => (
                        <li
                            key={order.id}
                            className="flex flex-col gap-3 rounded-2xl border border-line bg-surface p-4"
                        >
                            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                                <p className="text-2xl font-semibold text-ink">
                                    Замовлення <OrderNo id={order.id} />
                                    <span className="ml-3 text-lg font-normal text-ink-muted">
                                        {order.customer}
                                        {order.external_number
                                            ? ` · їхній № ${order.external_number}`
                                            : ''}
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
                                {order.items.map((item) => (
                                    <li key={item.battery_id}>
                                        <OrderItemRow
                                            order={order}
                                            item={item}
                                            chosen={
                                                `order:${order.id}:${item.battery_id}` ===
                                                selectedKey
                                            }
                                            onPick={onPick}
                                        />
                                    </li>
                                ))}
                            </ul>
                        </li>
                    ))}
                </ul>
            )}
            {printed.length > 0 && (
                <p className="text-lg text-ink-muted">
                    Надруковано повністю, чекають наступних етапів:{' '}
                    <OrderNos ids={printed.map((order) => order.id)} />
                </p>
            )}
        </div>
    );
}

function OrderItemRow({
    order,
    item,
    chosen,
    onPick,
}: {
    order: StationOrder;
    item: StationOrderItem;
    chosen: boolean;
    onPick: OrderPickerProps['onPick'];
}) {
    const thumb = catalogThumbUrl('battery', item.battery_id, item.battery?.media);
    const picture = thumb ? (
        <img
            src={thumb}
            alt=""
            className="h-14 w-14 shrink-0 rounded-lg border border-line bg-canvas object-cover"
        />
    ) : null;

    // «У-8»: printed in full — said, never offered; the server would refuse the run.
    if (item.remaining <= 0) {
        return (
            <div
                data-testid="order-item-printed"
                className="flex w-full items-center gap-4 rounded-lg border border-line px-4 py-3 text-ink-muted"
            >
                {picture}
                <span className="min-w-0 flex-1 break-words">{item.article}</span>
                <span className="flex shrink-0 items-center gap-2 text-lg tnum">
                    <Check aria-hidden="true" className="h-5 w-5 text-success" strokeWidth={3} />
                    {`надруковано все - ${count(item.quantity)} з ${count(item.quantity)}`}
                </span>
            </div>
        );
    }

    return (
        <button
            type="button"
            aria-pressed={chosen}
            className={`${CHOICE_BASE} flex w-full items-center gap-4 ${chosen ? CHOICE_ON : CHOICE_OFF}`}
            onClick={() => onPick(order, item)}
        >
            {picture}
            <span className="min-w-0 flex-1 break-words text-ink">{item.article}</span>
            <span className="shrink-0 text-lg font-normal tnum text-ink-muted">
                {`залишилось ${count(item.remaining)} з ${count(item.quantity)}`}
            </span>
        </button>
    );
}
