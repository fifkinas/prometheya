import { Fragment, useMemo, useState, type ReactNode } from 'react';
import { ChevronDown, ChevronRight } from 'lucide-react';

import type { Order } from '@/api/orders.api';
import { Button } from '@/components/ui';
import { formatFullDate } from '@/lib/date';

import { etaSentence } from '../etaWords';
import { OrderNo } from '../OrderNo';
import { StockWord } from '../StockWord';
import { isOverdue, pieces } from '../words';
import { OrderPacks } from './OrderPacks';
import {
    articleRows,
    boardColumns,
    etaShort,
    orderRows,
    stockShort,
    sumCells,
    type ArticleLine,
    type BoardColumn,
    type Cells,
} from './boardRows';

type Grouping = 'orders' | 'articles';

const GROUPINGS: { id: Grouping; label: string }[] = [
    { id: 'orders', label: 'за замовленням' },
    { id: 'articles', label: 'за артикулом' },
];

/** The count cells of one row; an empty cell where the stage is not on that order's route. */
function CountCells({
    columns,
    cells,
    strong = false,
}: {
    columns: readonly BoardColumn[];
    cells: Cells;
    strong?: boolean;
}) {
    return (
        <>
            {columns.map((column) => {
                const value = cells[column.key];
                return (
                    <td
                        key={column.key}
                        className={`px-2 py-2 text-right align-top tabular-nums ${
                            column.muted ? 'text-ink-muted' : 'text-ink'
                        } ${strong ? 'font-semibold' : ''}`}
                    >
                        {value == null ? (
                            <span className="sr-only">немає в маршруті</span>
                        ) : (
                            pieces(value)
                        )}
                    </td>
                );
            })}
        </>
    );
}

/** The ▸/▾ in front of a row that opens. */
function Toggle({
    open,
    onToggle,
    children,
}: {
    open: boolean;
    onToggle: () => void;
    children: ReactNode;
}) {
    const Icon = open ? ChevronDown : ChevronRight;
    return (
        <button
            type="button"
            aria-expanded={open}
            onClick={onToggle}
            className="flex w-full items-start gap-2 text-left hover:text-accent-text focus-visible:text-accent-text"
        >
            <Icon size={18} aria-hidden="true" className="mt-0.5 shrink-0 text-ink-muted" />
            <span className="flex min-w-0 flex-col gap-0.5">{children}</span>
        </button>
    );
}

/** One article line, and the packs behind it once asked for. */
function LineRows({
    line,
    label,
    columns,
    open,
    onToggle,
}: {
    line: ArticleLine;
    label: ReactNode;
    columns: readonly BoardColumn[];
    open: boolean;
    onToggle: () => void;
}) {
    const itemId = line.item.item_id;
    return (
        <>
            <tr className="border-b border-line bg-surface-raised">
                <th scope="row" className="py-2 pr-4 pl-8 text-left align-top font-normal">
                    {itemId === undefined ? (
                        <span className="flex flex-col gap-0.5">{label}</span>
                    ) : (
                        <Toggle open={open} onToggle={onToggle}>
                            {label}
                        </Toggle>
                    )}
                </th>
                <CountCells columns={columns} cells={line.cells} />
            </tr>
            {open && itemId !== undefined && (
                <tr className="border-b border-line">
                    <td colSpan={columns.length + 1} className="py-3 pr-2 pl-14">
                        <OrderPacks orderId={line.order.id} itemId={itemId} />
                    </td>
                </tr>
            )}
        </>
    );
}

const articleLabel = (line: ArticleLine) => (
    <>
        <span className="font-mono text-ink">{line.item.article}</span>
        {line.item.display_name && (
            <span className="text-xs text-ink-muted">{line.item.display_name}</span>
        )}
    </>
);

/**
 * The order's name (`orderName`): the customer's number, else «№ id» drawn as
 * a sign (`OrderNo`, P-167) — the board took the list's place and keeps its sign.
 */
function OrderName({ order }: { order: Pick<Order, 'id' | 'external_number'> }) {
    const external = order.external_number?.trim();
    return external ? <>{external}</> : <OrderNo id={order.id} />;
}

/** What an order row says beside its numbers: name, customer, due date, the date it will be ready, stock. */
function OrderLabel({ order, today }: { order: Order; today: string }) {
    const overdue = isOverdue(order, today);
    const eta = etaShort(order.eta);
    const stock = stockShort(order.stock);
    return (
        <>
            <span className="flex flex-wrap items-baseline gap-x-2">
                <span className="font-semibold text-ink">
                    <OrderName order={order} />
                </span>
                {order.external_number?.trim() && (
                    <span className="text-xs text-ink-muted">
                        <OrderNo id={order.id} />
                    </span>
                )}
            </span>
            <span className="text-sm text-ink">{order.customer}</span>
            <span className="flex flex-wrap gap-x-3 text-xs text-ink-muted">
                {order.due_date && (
                    <span className={overdue ? 'font-semibold text-danger' : undefined}>
                        термін {formatFullDate(order.due_date)}
                        {overdue ? ' — минув' : ''}
                    </span>
                )}
                {eta && (
                    <span className={order.eta?.state === 'unknown' ? 'text-warning' : undefined}>
                        {eta}
                    </span>
                )}
                {stock && (
                    <span
                        className={
                            order.stock?.status === 'short'
                                ? 'font-semibold text-danger'
                                : order.stock?.status === 'unknown'
                                  ? 'text-warning'
                                  : undefined
                        }
                    >
                        {stock}
                    </span>
                )}
            </span>
        </>
    );
}

/** The opened order: the date in a sentence, what is missing in full, the way to the order page. */
function OrderDetails({
    order,
    colSpan,
    onOpen,
}: {
    order: Order;
    colSpan: number;
    onOpen: () => void;
}) {
    return (
        <tr className="border-b border-line bg-surface-raised">
            <td colSpan={colSpan} className="py-2 pr-2 pl-8">
                <div className="flex flex-col items-start gap-1">
                    {order.eta && (
                        <span
                            className={`text-sm ${order.eta.state === 'unknown' ? 'text-warning' : 'text-ink'}`}
                        >
                            {etaSentence(order.eta)}
                        </span>
                    )}
                    {order.stock && <StockWord order={order} stock={order.stock} />}
                    <Button variant="outline" size="sm" onClick={onOpen}>
                        Відкрити замовлення
                    </Button>
                </div>
            </td>
        </tr>
    );
}

/**
 * «В роботі» — the board of the orders in work («ЗВ-2», P-91 §2, P-131,
 * P-183): a row per order (or, «За артикулом», per article), opened into a
 * line per article, every line the cumulative count past each stage of that
 * order's own route, and the packs behind a line 200 a page.
 *
 * A table, because the question is read across AND down: across, how far one
 * order has come; down, how much stands at one stage in the whole queue.
 * «Всього» adds up exactly the rows on screen.
 */
export function OrdersBoard({
    orders,
    today,
    onOpen,
    lead,
}: {
    orders: readonly Order[];
    today: string;
    onOpen: (id: number) => void;
    /** Beside «Рядки»: the plant's day («ЗВ-13»). */
    lead?: ReactNode;
}) {
    const [grouping, setGrouping] = useState<Grouping>('orders');
    const [open, setOpen] = useState<ReadonlySet<string>>(() => new Set());
    const toggle = (key: string) =>
        setOpen((was) => {
            const next = new Set(was);
            if (next.has(key)) next.delete(key);
            else next.add(key);
            return next;
        });

    const columns = useMemo(() => boardColumns(orders), [orders]);
    const byOrder = useMemo(() => orderRows(orders, columns), [orders, columns]);
    const byArticle = useMemo(() => articleRows(orders, columns), [orders, columns]);
    const rows = grouping === 'orders' ? byOrder : byArticle;
    const total = sumCells(
        rows.map((row) => row.cells),
        columns,
    );
    const span = columns.length + 1;

    return (
        <div className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
                <div className="min-w-0">{lead}</div>
                <div role="group" aria-label="Рядки" className="flex items-center gap-4 text-sm">
                    <span className="text-ink-subtle">Рядки:</span>
                    {GROUPINGS.map(({ id, label }) => (
                        <button
                            key={id}
                            type="button"
                            aria-pressed={id === grouping}
                            onClick={() => setGrouping(id)}
                            className={`min-h-11 border-b-2 md:min-h-8 ${
                                id === grouping
                                    ? 'border-ink-muted font-semibold text-ink'
                                    : 'border-transparent text-ink-muted hover:text-ink'
                            }`}
                        >
                            {label}
                        </button>
                    ))}
                </div>
            </div>
            <div className="overflow-x-auto">
                <table className="w-full border-collapse text-sm">
                    <thead>
                        <tr className="border-b border-line text-ink-muted">
                            <th scope="col" className="py-2 pr-4 text-left font-semibold">
                                {grouping === 'orders' ? 'Замовлення' : 'Артикул'}
                            </th>
                            {columns.map((column) => (
                                <th
                                    key={column.key}
                                    scope="col"
                                    className="px-2 py-2 text-right font-semibold whitespace-nowrap"
                                >
                                    {column.header}
                                </th>
                            ))}
                        </tr>
                    </thead>
                    <tbody>
                        {grouping === 'orders'
                            ? byOrder.map((row) => (
                                  <Fragment key={row.key}>
                                      <tr className="border-b border-line">
                                          <th
                                              scope="row"
                                              className="py-2 pr-4 text-left align-top font-normal"
                                          >
                                              <Toggle
                                                  open={open.has(row.key)}
                                                  onToggle={() => toggle(row.key)}
                                              >
                                                  <OrderLabel order={row.order} today={today} />
                                              </Toggle>
                                          </th>
                                          <CountCells columns={columns} cells={row.cells} strong />
                                      </tr>
                                      {open.has(row.key) && (
                                          <>
                                              <OrderDetails
                                                  order={row.order}
                                                  colSpan={span}
                                                  onOpen={() => onOpen(row.order.id)}
                                              />
                                              {row.lines.map((line) => (
                                                  <LineRows
                                                      key={line.key}
                                                      line={line}
                                                      label={articleLabel(line)}
                                                      columns={columns}
                                                      open={open.has(`packs-${line.key}`)}
                                                      onToggle={() => toggle(`packs-${line.key}`)}
                                                  />
                                              ))}
                                          </>
                                      )}
                                  </Fragment>
                              ))
                            : byArticle.map((row) => (
                                  <Fragment key={row.key}>
                                      <tr className="border-b border-line">
                                          <th
                                              scope="row"
                                              className="py-2 pr-4 text-left align-top font-normal"
                                          >
                                              <Toggle
                                                  open={open.has(row.key)}
                                                  onToggle={() => toggle(row.key)}
                                              >
                                                  <span className="font-mono font-semibold text-ink">
                                                      {row.article}
                                                  </span>
                                                  {row.displayName && (
                                                      <span className="text-xs text-ink-muted">
                                                          {row.displayName}
                                                      </span>
                                                  )}
                                              </Toggle>
                                          </th>
                                          <CountCells columns={columns} cells={row.cells} strong />
                                      </tr>
                                      {open.has(row.key) &&
                                          row.lines.map((line) => (
                                              <LineRows
                                                  key={line.key}
                                                  line={line}
                                                  label={
                                                      <>
                                                          <span className="text-ink">
                                                              <OrderName order={line.order} />
                                                          </span>
                                                          <span className="text-xs text-ink-muted">
                                                              {line.order.customer}
                                                          </span>
                                                      </>
                                                  }
                                                  columns={columns}
                                                  open={open.has(`packs-${line.key}`)}
                                                  onToggle={() => toggle(`packs-${line.key}`)}
                                              />
                                          ))}
                                  </Fragment>
                              ))}
                    </tbody>
                    <tfoot>
                        <tr className="border-t-2 border-line">
                            <th scope="row" className="py-2 pr-4 text-left font-semibold text-ink">
                                Всього
                            </th>
                            <CountCells columns={columns} cells={total} strong />
                        </tr>
                    </tfoot>
                </table>
            </div>
        </div>
    );
}
