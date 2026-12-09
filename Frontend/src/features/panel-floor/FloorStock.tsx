import type { FloorMaterial } from '@/api/floor.api';
import { Badge } from '@/components/ui';
import { CardNote, OverviewCard } from '@/features/panel-overview/parts';

import FloorFrame from './FloorFrame';

/** «44,4» — a quantity as a person writes it. */
export const quantityWords = (n: number): string =>
    n.toLocaleString('uk-UA', { maximumFractionDigits: 4 });

const shortWords = (material: FloorMaterial): string =>
    material.short
        .map((s) => `${s.order_number}: ${quantityWords(s.quantity)} ${material.unit}`)
        .join(', ');

/**
 * «Склад › Залишки» for the order partner («ЗВ-4»): the shelf as a list —
 * each material with its quantity, and «не вистачає» with the orders in work
 * it falls short for. Read-only: no moves, no prices, no warehouses.
 */
export default function FloorStock() {
    return (
        <FloorFrame testId="floor-stock">
            {({ shelf }) => {
                const lacking = shelf.orders.filter((o) => o.status === 'short');
                return (
                    <div className="flex flex-col gap-3.5">
                        {lacking.length > 0 && (
                            <OverviewCard id="floor-orders-short" title="Замовлення, яким бракує">
                                <ul className="m-0 list-none p-0">
                                    {lacking.map((order) => (
                                        <li
                                            key={order.order_number}
                                            className="border-t border-line px-4 py-2 text-[14px] first:border-t-0"
                                        >
                                            <b className="font-semibold text-ink">
                                                {order.order_number}
                                            </b>{' '}
                                            <span className="text-ink-muted">не вистачає:</span>{' '}
                                            <span className="tabular-nums text-ink">
                                                {order.short
                                                    .map(
                                                        (line) =>
                                                            `${line.name} ${quantityWords(line.quantity)} ${line.unit}`,
                                                    )
                                                    .join(', ')}
                                            </span>
                                        </li>
                                    ))}
                                </ul>
                            </OverviewCard>
                        )}
                        <OverviewCard id="floor-shelf" title="Залишки">
                            {shelf.materials.length === 0 ? (
                                <CardNote>На складі ще немає жодного матеріалу.</CardNote>
                            ) : (
                                <table className="w-full border-collapse text-[14px]">
                                    <thead>
                                        <tr className="text-left text-[12.5px] text-ink-muted">
                                            <th className="px-4 pb-1.5 font-semibold">Матеріал</th>
                                            <th className="px-4 pb-1.5 text-right font-semibold">
                                                Є
                                            </th>
                                            <th className="px-4 pb-1.5 font-semibold">
                                                Не вистачає
                                            </th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {shelf.materials.map((material, index) => (
                                            <tr
                                                key={`${material.name}-${String(index)}`}
                                                className="border-t border-line"
                                            >
                                                <td className="px-4 py-1.5 text-ink">
                                                    {material.name}
                                                </td>
                                                <td className="whitespace-nowrap px-4 py-1.5 text-right tabular-nums text-ink">
                                                    {quantityWords(material.quantity)}{' '}
                                                    {material.unit}
                                                </td>
                                                <td className="px-4 py-1.5">
                                                    {material.short.length > 0 ? (
                                                        <span className="inline-flex flex-wrap items-center gap-2">
                                                            <Badge tone="danger">не вистачає</Badge>
                                                            <span className="text-ink tabular-nums">
                                                                {shortWords(material)}
                                                            </span>
                                                        </span>
                                                    ) : null}
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            )}
                        </OverviewCard>
                    </div>
                );
            }}
        </FloorFrame>
    );
}
