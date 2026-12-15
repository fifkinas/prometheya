import type { BatteryInsight, BatteryOrder } from '@/api/orderInsight.api';
import { STAGE_LOOK } from '@/features/production/stageColors';
import { formatFullDate } from '@/lib/date';

import { OrderNo } from '../OrderNo';
import { pieces } from '../words';
import { lookOf } from './batteryWords';

type Data = NonNullable<BatteryInsight['orders']['data']>;

interface Column {
    key: string;
    head: string;
    of: (one: BatteryOrder) => number | undefined;
    /** Of every order together; a stage has none, the orders tick different ones. */
    sum?: number;
}

/** «Замовлено», a column per stage some order ticks, and what is sent, on the shelf and owed. */
function columnsOf({ orders, totals }: Data): Column[] {
    const stages = new Set(orders.flatMap((one) => one.stages.map(({ stage }) => stage)));
    return [
        { key: 'ordered', head: 'Замовлено', of: (one) => one.ordered, sum: totals.ordered },
        ...[...stages].map((stage): Column => {
            const look = lookOf(stage);
            return {
                key: stage,
                head: look ? STAGE_LOOK[look].word : stage,
                of: (one) => one.stages.find((own) => own.stage === stage)?.count,
            };
        }),
        { key: 'sent', head: 'Відправлено', of: (one) => one.sent, sum: totals.sent },
        { key: 'on_shelf', head: 'На полиці', of: (one) => one.on_shelf, sum: totals.on_shelf },
        { key: 'left', head: 'Залишилось', of: (one) => one.left, sum: totals.left },
    ];
}

const NUMBER = 'px-2 py-2 text-right whitespace-nowrap';

/** The orders in work that ask for one battery; cards where the page is narrow. */
export function BatteryOrders({
    data,
    today,
    onOpen,
}: {
    data: Data;
    today: string;
    onOpen: (id: number) => void;
}) {
    const columns = columnsOf(data);
    return (
        <table className="block w-full border-collapse text-sm tabular-nums @3xl:table">
            <thead className="hidden @3xl:table-header-group">
                <tr className="border-b border-line text-left text-ink-muted">
                    <th scope="col" className="py-2 pr-3 font-semibold">
                        Замовлення
                    </th>
                    {columns.map((column) => (
                        <th key={column.key} scope="col" className={`${NUMBER} font-semibold`}>
                            {column.head}
                        </th>
                    ))}
                    <th scope="col" className="py-2 pl-3 font-semibold">
                        Термін
                    </th>
                </tr>
            </thead>
            <tbody className="block @3xl:table-row-group">
                {data.orders.map((one) => {
                    const late =
                        one.due_date !== null &&
                        one.due_date < today &&
                        one.left + one.on_shelf > 0;
                    return (
                        <tr
                            key={one.item_id}
                            className="grid grid-cols-2 gap-x-6 gap-y-1 border-b border-line py-3 @3xl:table-row"
                        >
                            <th
                                scope="row"
                                className="col-span-2 text-left font-normal @3xl:table-cell @3xl:py-2 @3xl:pr-3"
                            >
                                <button
                                    type="button"
                                    onClick={() => onOpen(one.order_id)}
                                    className="mr-2 inline-flex min-h-11 items-center font-semibold text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink md:min-h-8"
                                >
                                    <OrderNo id={one.order_id} />
                                </button>
                                <span className="text-ink">{one.customer}</span>
                            </th>
                            {columns.map((column) => {
                                const value = column.of(one);
                                return (
                                    <td
                                        key={column.key}
                                        className={`${value === undefined ? 'hidden' : 'flex justify-between gap-2'} @3xl:table-cell @3xl:px-2 @3xl:py-2 @3xl:text-right`}
                                    >
                                        <span className="text-ink-muted @3xl:hidden">
                                            {column.head}
                                        </span>
                                        <span
                                            className={`${value === 0 ? 'text-ink-muted' : 'text-ink'} ${column.key === 'left' ? 'font-semibold' : ''}`}
                                        >
                                            {value === undefined ? '' : pieces(value)}
                                        </span>
                                    </td>
                                );
                            })}
                            <td className="col-span-2 flex flex-wrap gap-x-2 @3xl:table-cell @3xl:py-2 @3xl:pl-3 @3xl:whitespace-nowrap">
                                <span className="text-ink-muted @3xl:hidden">Термін</span>
                                <span className={one.due_date ? 'text-ink' : 'text-ink-muted'}>
                                    {one.due_date ? formatFullDate(one.due_date) : 'не вказано'}
                                </span>
                                {late && (
                                    <span className="font-semibold text-danger @3xl:ml-2">
                                        прострочено
                                    </span>
                                )}
                            </td>
                        </tr>
                    );
                })}
            </tbody>
            {data.orders.length > 1 && (
                <tfoot className="hidden @3xl:table-footer-group">
                    <tr className="text-ink">
                        <th scope="row" className="py-2 pr-3 text-left font-semibold">
                            Всього
                        </th>
                        {columns.map((column) => (
                            <td key={column.key} className={`${NUMBER} font-semibold`}>
                                {column.sum === undefined ? '' : pieces(column.sum)}
                            </td>
                        ))}
                        <td />
                    </tr>
                </tfoot>
            )}
        </table>
    );
}
