import { Fragment, useMemo, useState, type ReactNode } from 'react';
import { ChevronDown, ChevronRight } from 'lucide-react';

import type { Trend, TrendCounts } from '@/api/orderInsight.api';
import type { Order } from '@/api/orders.api';
import { Button } from '@/components/ui';
import { StageKey } from '@/features/production/StageKey';

import { kyivClock, kyivISODate } from '../../production/kyivClock';
import { ArticleName } from '../ArticleName';
import { etaSentence } from '../etaWords';
import { DAY_AGAINST } from '../insight/dayAgainst';
import { TrendCell } from '../insight/TrendCell';
import { trendSentence } from '../insight/trendWords';
import { OrderNo } from '../OrderNo';
import { OrderProgress, type OrderProgressProps } from '../OrderProgress';
import { StockWord } from '../StockWord';
import { pieces } from '../words';
import { OrderPacks } from './OrderPacks';
import {
    articleRows,
    boardColumns,
    orderRows,
    orderStages,
    stockShort,
    sumCells,
    type ArticleLine,
    type BoardColumn,
    type Cells,
} from './boardRows';
import { boardLook, type BoardLook } from './boardLook';
import {
    boardLegend,
    leftWords,
    lineTrend,
    orderTrend,
    sumCounts,
    termWords,
    TONE_TEXT,
    type Said,
} from './boardWords';

type Grouping = 'orders' | 'articles';

const GROUPINGS: { id: Grouping; label: string }[] = [
    { id: 'orders', label: 'за замовленням' },
    { id: 'articles', label: 'за артикулом' },
];

/** Articles an order's row names before the rest of them become a number. */
const NAMED = 3;

/** What every row of the table is drawn with. */
interface Board {
    columns: readonly BoardColumn[];
    look: BoardLook;
    /** «Виконано» and «Термін» are an order's: a row per article has neither. */
    byOrder: boolean;
    trend: Trend | undefined;
}

/** The count cells of one row; an empty cell where the stage is not on that order's route. */
function CountCells({
    board: { columns, look },
    cells,
    strong = false,
    left,
}: {
    board: Board;
    cells: Cells;
    strong?: boolean;
    /** The words under «Залишилось». */
    left?: Said | null;
}) {
    return (
        <>
            {columns.map((column) => {
                const value = cells[column.key];
                if (value == null) {
                    return (
                        <td key={column.key} className={look.emptyCell}>
                            <span className="sr-only">немає в маршруті</span>
                        </td>
                    );
                }
                const owed = column.key === 'remaining';
                const tone = owed && left ? TONE_TEXT[left.tone] : '';
                const ink = column.muted || value === 0 ? 'text-ink-muted' : 'text-ink';
                return (
                    <td key={column.key} className={owed ? look.owed : look.cell}>
                        <span className={look.cellLabel}>{column.header}</span>
                        <span
                            className={`tabular-nums ${tone || ink} ${strong || owed ? 'font-semibold' : ''}`}
                        >
                            {pieces(value)}
                        </span>
                        {owed && left && (
                            <span className={`block text-xs whitespace-nowrap ${tone}`}>
                                {left.text}
                            </span>
                        )}
                    </td>
                );
            })}
        </>
    );
}

function DoneCell({ look, progress }: { look: BoardLook; progress?: OrderProgressProps }) {
    return (
        <td className={look.done}>{progress && <OrderProgress {...progress} variant="cell" />}</td>
    );
}

function TodayCell({
    look,
    counts,
    trend,
}: {
    look: BoardLook;
    counts: TrendCounts | undefined;
    trend: Trend | undefined;
}) {
    return (
        <td className={look.today}>
            {trend && counts && (
                <>
                    <span className={look.cellLabel}>Сьогодні</span>
                    <TrendCell counts={counts} day={kyivISODate(trend.spans.now.to)} />
                </>
            )}
        </td>
    );
}

/** The chevron in front of a row that opens. */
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
            className="flex min-h-11 w-full items-center gap-2 text-left hover:text-accent-text focus-visible:text-accent-text md:min-h-0 md:items-start"
        >
            <Icon size={18} aria-hidden="true" className="shrink-0 text-ink-muted md:mt-0.5" />
            <span className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
                {children}
            </span>
        </button>
    );
}

const progressOf = (one: {
    percent?: number | undefined;
    ready: number;
    total: number;
    passed?: OrderProgressProps['passed'];
    bar?: OrderProgressProps['bar'];
    /** The order's own line: its last stage colours the finished part. */
    stages: readonly string[];
}): OrderProgressProps => ({
    percent: one.percent,
    ready: one.ready,
    total: one.total,
    passed: one.passed,
    bar: one.bar,
    routeStages: one.stages,
});

/** One article line, and the packs behind it once asked for. */
function LineRows({
    line,
    label,
    under,
    board,
    open,
    onToggle,
}: {
    line: ArticleLine;
    label: ReactNode;
    /** Under the label, outside the press that opens the packs. */
    under?: ReactNode;
    board: Board;
    open: boolean;
    onToggle: () => void;
}) {
    const { look, columns } = board;
    const itemId = line.item.item_id;
    return (
        <>
            <tr className={`${look.row} bg-surface-raised`}>
                <th scope="row" className={`${look.first} pl-6`}>
                    {itemId === undefined ? (
                        label
                    ) : (
                        <Toggle open={open} onToggle={onToggle}>
                            {label}
                        </Toggle>
                    )}
                    {under && <span className="block pl-[26px]">{under}</span>}
                </th>
                {board.byOrder && (
                    <DoneCell
                        look={look}
                        progress={progressOf({
                            ...line.item,
                            total: line.item.quantity,
                            stages: orderStages(line.order),
                        })}
                    />
                )}
                <CountCells board={board} cells={line.cells} />
                {board.byOrder && <td className={look.emptyCell} />}
                <TodayCell
                    look={look}
                    trend={board.trend}
                    counts={lineTrend(board.trend, line.order.id, line.item)}
                />
            </tr>
            {open && itemId !== undefined && (
                <tr className={look.row}>
                    <td colSpan={columns.length + 4} className={`${look.wide} sm:pl-14`}>
                        <OrderPacks orderId={line.order.id} itemId={itemId} />
                    </td>
                </tr>
            )}
        </>
    );
}

/** Under the order's name: its articles, each opening its battery, and the stock in a word. */
function OrderBelow({ order }: { order: Order }) {
    const stock = stockShort(order.stock);
    const more = order.items.length - NAMED;
    return (
        <span className="flex min-w-0 flex-col gap-0.5 pl-[26px]">
            {order.items.slice(0, NAMED).map((item) => (
                <ArticleName
                    key={item.item_id ?? item.battery_id}
                    batteryId={item.battery_id}
                    article={item.article}
                    quantity={order.items.length > 1 ? pieces(item.quantity) : undefined}
                />
            ))}
            {more > 0 && <span className="text-xs text-ink-muted">і ще {more} в рядку нижче</span>}
            {stock && (
                <span
                    className={`text-xs ${
                        order.stock?.status === 'short'
                            ? 'font-semibold text-danger'
                            : order.stock?.status === 'unknown'
                              ? 'text-warning'
                              : 'text-ink-muted'
                    }`}
                >
                    {stock}
                </span>
            )}
        </span>
    );
}

/**
 * The order's sign («№» beside mono digits, P-167), whose it is, and the number
 * the customer gave it: in that order, so two orders of one firm are told
 * apart by what the plant calls them.
 */
function OrderSign({ order }: { order: Pick<Order, 'id' | 'customer' | 'external_number'> }) {
    const external = order.external_number?.trim();
    return (
        <>
            <span className="font-semibold text-ink">
                <OrderNo id={order.id} />
            </span>
            <span className="text-ink">{order.customer}</span>
            {external && (
                <span className="text-xs text-ink-muted">
                    їхній <span className="whitespace-nowrap">№ {external}</span>
                </span>
            )}
        </>
    );
}

/** The opened order: the date in a sentence, what is missing in full, the way to the order page. */
function OrderDetails({
    order,
    board,
    onOpen,
}: {
    order: Order;
    board: Board;
    onOpen: () => void;
}) {
    const { trend } = board;
    const counts = orderTrend(trend, order.id);
    return (
        <tr className={`${board.look.row} bg-surface-raised`}>
            <td colSpan={board.columns.length + 4} className={`${board.look.wide} sm:pl-8`}>
                <div className="flex flex-col items-start gap-1 py-1">
                    {order.eta && (
                        <span
                            className={`text-sm ${order.eta.state === 'unknown' ? 'text-warning' : 'text-ink'}`}
                        >
                            {etaSentence(order.eta)}
                        </span>
                    )}
                    {trend && counts && (
                        <span className="text-sm text-ink">
                            {trendSentence(
                                counts,
                                {
                                    period: 'day',
                                    against: DAY_AGAINST,
                                    today: kyivISODate(trend.spans.now.to),
                                },
                                kyivClock(trend.spans.now.to),
                            )}
                        </span>
                    )}
                    {order.stock && <StockWord order={order} stock={order.stock} />}
                    <Button variant="secondary" size="sm" className="mt-1" onClick={onOpen}>
                        Відкрити замовлення
                    </Button>
                </div>
            </td>
        </tr>
    );
}

/**
 * «В роботі» — the board of the orders in work («ЗВ-2», P-91 §2, P-131,
 * P-183): a row per order (or, «за артикулом», per article), opened into a
 * line per article, every line the cumulative count past each stage of that
 * order's own route, and the packs behind a line 200 a page.
 *
 * A table, because the question is read across AND down: across, how far one
 * order has come; down, how much stands at one stage in the whole queue.
 * «Всього» adds up exactly the rows on screen. Where the board is narrower
 * than its columns need (`boardLook`), the same rows are cards: nothing
 * scrolls sideways on a phone.
 */
export function OrdersBoard({
    orders,
    today,
    onOpen,
    trend,
    lead,
}: {
    orders: readonly Order[];
    today: string;
    onOpen: (id: number) => void;
    /** «Сьогодні» of every row («ЗВ-13»); absent while it is read or where it failed. */
    trend?: Trend | undefined;
    /** Beside «Рядки»: the plant's day. */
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
    const look = boardLook(columns.length);
    const board: Board = { columns, look, byOrder: grouping === 'orders', trend };
    const made = sumCounts(byOrder.flatMap((row) => orderTrend(trend, row.order.id) ?? []));
    const head = (text: string, className: string) => (
        <th scope="col" className={`font-semibold whitespace-nowrap ${className}`}>
            {text}
        </th>
    );
    const lineRows = (line: ArticleLine, label: ReactNode, under?: ReactNode) => (
        <LineRows
            key={line.key}
            line={line}
            label={label}
            under={under}
            board={board}
            open={open.has(`packs-${line.key}`)}
            onToggle={() => toggle(`packs-${line.key}`)}
        />
    );

    return (
        <div className="flex flex-col gap-3">
            <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
                <div className="min-w-0 flex-1">{lead}</div>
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
            <div className="@container min-w-0">
                <table aria-label="Замовлення в роботі" className={look.table}>
                    <thead className={look.head}>
                        <tr className="border-b border-line text-left text-ink-muted">
                            {head(board.byOrder ? 'Замовлення' : 'Артикул', 'py-2 pr-3')}
                            {board.byOrder && head('Виконано', look.doneHead)}
                            {columns.map((column) => (
                                <Fragment key={column.key}>
                                    {head(column.header, 'px-1.5 py-2 text-right')}
                                </Fragment>
                            ))}
                            {board.byOrder && head('Термін', 'py-2 pr-1.5 pl-3')}
                            {head('Сьогодні', 'py-2 pl-1.5 text-right')}
                        </tr>
                    </thead>
                    <tbody className={look.body}>
                        {board.byOrder
                            ? byOrder.map(({ key, order, cells, lines }) => {
                                  const term = termWords(order, today);
                                  const counts = orderTrend(trend, order.id);
                                  const progress = progressOf({
                                      ...order,
                                      stages: orderStages(order),
                                  });
                                  return (
                                      <Fragment key={key}>
                                          <tr className={look.row}>
                                              <th scope="row" className={look.first}>
                                                  <Toggle
                                                      open={open.has(key)}
                                                      onToggle={() => toggle(key)}
                                                  >
                                                      <OrderSign order={order} />
                                                  </Toggle>
                                                  <OrderBelow order={order} />
                                                  <span className={look.doneFold}>
                                                      <OrderProgress {...progress} variant="cell" />
                                                  </span>
                                              </th>
                                              <DoneCell look={look} progress={progress} />
                                              <CountCells
                                                  board={board}
                                                  cells={cells}
                                                  left={leftWords(
                                                      order,
                                                      (cells.remaining ?? 0) + (cells.shelf ?? 0),
                                                      cells.shelf ?? 0,
                                                      today,
                                                  )}
                                              />
                                              <td className={look.term}>
                                                  <span className={look.cellLabel}>Термін</span>
                                                  <span
                                                      className={
                                                          term.date ? 'text-ink' : 'text-ink-muted'
                                                      }
                                                  >
                                                      {term.date ?? 'не вказано'}
                                                  </span>
                                                  {term.state && (
                                                      <span
                                                          className={`text-xs ${look.termState} ${TONE_TEXT[term.state.tone]}`}
                                                      >
                                                          {term.state.text}
                                                      </span>
                                                  )}
                                              </td>
                                              <TodayCell
                                                  look={look}
                                                  trend={trend}
                                                  counts={counts}
                                              />
                                          </tr>
                                          {open.has(key) && (
                                              <>
                                                  <OrderDetails
                                                      order={order}
                                                      board={board}
                                                      onOpen={() => onOpen(order.id)}
                                                  />
                                                  {lines.map((line) =>
                                                      lineRows(
                                                          line,
                                                          <>
                                                              <span className="font-mono text-ink">
                                                                  {line.item.article}
                                                              </span>
                                                              {line.item.display_name && (
                                                                  <span className="text-xs text-ink-muted">
                                                                      {line.item.display_name}
                                                                  </span>
                                                              )}
                                                          </>,
                                                      ),
                                                  )}
                                              </>
                                          )}
                                      </Fragment>
                                  );
                              })
                            : byArticle.map((row) => (
                                  <Fragment key={row.key}>
                                      <tr className={look.row}>
                                          <th scope="row" className={look.first}>
                                              <span className="flex min-w-0 items-start gap-1">
                                                  <span className="shrink-0">
                                                      <Toggle
                                                          open={open.has(row.key)}
                                                          onToggle={() => toggle(row.key)}
                                                      >
                                                          <span className="sr-only">
                                                              Замовлення з {row.article}
                                                          </span>
                                                      </Toggle>
                                                  </span>
                                                  <span className="min-w-0">
                                                      <ArticleName
                                                          batteryId={row.batteryId}
                                                          article={row.article}
                                                      />
                                                      {row.displayName && (
                                                          <span className="block text-xs text-ink-muted">
                                                              {row.displayName}
                                                          </span>
                                                      )}
                                                  </span>
                                              </span>
                                          </th>
                                          <CountCells board={board} cells={row.cells} />
                                          <TodayCell
                                              look={look}
                                              trend={trend}
                                              counts={sumCounts(
                                                  row.lines.flatMap(
                                                      (line) =>
                                                          lineTrend(
                                                              trend,
                                                              line.order.id,
                                                              line.item,
                                                          ) ?? [],
                                                  ),
                                              )}
                                          />
                                      </tr>
                                      {open.has(row.key) &&
                                          row.lines.map((line) =>
                                              lineRows(line, <OrderSign order={line.order} />),
                                          )}
                                  </Fragment>
                              ))}
                    </tbody>
                    <tfoot className={look.foot}>
                        <tr className={`${look.row} border-t-2 border-b-0`}>
                            <th scope="row" className={`${look.first} font-semibold text-ink`}>
                                Всього
                            </th>
                            {board.byOrder && <DoneCell look={look} />}
                            <CountCells board={board} cells={total} strong />
                            {board.byOrder && <td className={look.emptyCell} />}
                            <td className={look.today}>
                                {made && (
                                    <>
                                        <span className={look.cellLabel}>Сьогодні</span>
                                        <span className="font-semibold text-ink tabular-nums">
                                            {made.now > 0 ? `+${pieces(made.now)}` : '0'}
                                        </span>
                                    </>
                                )}
                            </td>
                        </tr>
                    </tfoot>
                </table>
            </div>
            {board.byOrder && (
                <ul
                    aria-label="Кольори смуги"
                    className="m-0 flex list-none flex-wrap gap-x-5 gap-y-1 p-0 text-sm text-ink-muted"
                >
                    {boardLegend(orders).map((one) => (
                        <li key={one.word} className="flex items-center gap-2">
                            <StageKey {...one.mark} />
                            {one.word}
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}
