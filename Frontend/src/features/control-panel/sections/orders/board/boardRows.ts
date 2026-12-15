import type { Order, OrderEta, OrderItem, StockAnswer } from '@/api/orders.api';
import {
    BAR_STAGES,
    STAGE_LOOK,
    isBarStage,
    type BarStage,
} from '@/features/production/stageColors';
import { unitStageLabel } from '@/features/production/stageLabels';

import { itemPacked, itemPassed, itemStages } from '../stageBar';
import { SPOILED_STAGES } from '../words';

/**
 * The board «В роботі» («ЗВ-2», pictures approved 12.11.2026; P-91 §2, P-131,
 * P-183) as arithmetic: which columns stand, and what each line puts in them.
 *
 * Nothing here is a second calculation. A stage cell is `itemPassed` — the
 * very helper the order page's table reads («ЗВ-2b») — so «Зварено» is one
 * number on both screens: packs past welding, capped at the ordered quantity,
 * over the order's OWN ticked stages («ЗВ-5»). The board only adds up cells,
 * and only cells it shows.
 */

/** A cell: a count, or `null` where the stage is not on that order's route. */
export type Cell = number | null;

export type SpoiledStage = (typeof SPOILED_STAGES)[number];

export type ColumnKey = 'ordered' | BarStage | 'shipped' | 'shelf' | 'remaining' | SpoiledStage;

export interface BoardColumn {
    key: ColumnKey;
    header: string;
    /** A spoiled end state: muted, and shown only when not zero (P-91 §2). */
    muted?: boolean;
}

export type Cells = Partial<Record<ColumnKey, Cell>>;

/** One article of one order — the line every other row is a sum of. */
export interface ArticleLine {
    key: string;
    order: Order;
    item: OrderItem;
    cells: Cells;
}

/** «Усі замовлення»: an order and its articles. */
export interface OrderRow {
    key: string;
    order: Order;
    lines: ArticleLine[];
    cells: Cells;
}

/** «За артикулом»: one article across every order in work, and the orders under it. */
export interface ArticleRow {
    key: string;
    batteryId: number;
    article: string;
    displayName: string | null;
    lines: ArticleLine[];
    cells: Cells;
}

/** The work stages in the line's order — packing has its own rule below. */
const WORK_BAR_STAGES = BAR_STAGES.filter((stage) => stage !== 'packed');

/** The stages an order ticks, as the bar names them (an older answer: the four work stages). */
export function orderStages(order: Order): BarStage[] {
    return itemStages(order.items, order.route_stages);
}

/**
 * The columns: «Замовлено», one per work stage some order shown ticks (P-183:
 * the union, in the line's order), «Упаковано» when an order ticks packing or
 * any pack is packed («ЗВ-3», the order page's rule), then «Відправлено»,
 * «На полиці», «Залишилось», and a column per spoiled end state that is not
 * zero — «Брак», «Списано», «Викинуто», the order page's own columns («ЗВ-2b»).
 */
export function boardColumns(orders: readonly Order[]): BoardColumn[] {
    const ticked = new Set(orders.flatMap(orderStages));
    const items = orders.flatMap((order) => order.items);
    const columns: BoardColumn[] = [{ key: 'ordered', header: 'Замовлено' }];
    for (const stage of WORK_BAR_STAGES) {
        if (ticked.has(stage)) columns.push({ key: stage, header: STAGE_LOOK[stage].word });
    }
    if (ticked.has('packed') || items.some((item) => itemPacked(item) > 0)) {
        columns.push({ key: 'packed', header: STAGE_LOOK.packed.word });
    }
    columns.push(
        { key: 'shipped', header: 'Відправлено' },
        { key: 'shelf', header: 'На полиці' },
        { key: 'remaining', header: 'Залишилось' },
    );
    for (const stage of SPOILED_STAGES) {
        if (items.some((item) => (item.counts[stage] ?? 0) > 0)) {
            columns.push({ key: stage, header: unitStageLabel(stage), muted: true });
        }
    }
    return columns;
}

/** One article line: the order's own route decides which stage cells are empty. */
export function lineCells(order: Order, item: OrderItem): Cells {
    const route = order.route_stages;
    const ticked = new Set(orderStages(order));
    const shipped = item.shipped ?? 0;
    const cells: Cells = { ordered: item.quantity };
    for (const stage of WORK_BAR_STAGES) {
        cells[stage] = ticked.has(stage) ? itemPassed(item, stage, route) : null;
    }
    // Unticked, packing is still counted where it is scanned (P-127 §1): never empty.
    cells.packed = ticked.has('packed') ? itemPassed(item, 'packed', route) : itemPacked(item);
    cells.shipped = shipped;
    // An older server without «ЗВ-1» sent nothing: nothing was shipped, the shelf is the ready.
    cells.shelf = item.on_shelf ?? item.ready;
    // «Залишилось» is what is still to make (owner, 15.12.2026): the order less what
    // is ready, so it falls as the floor works, not only when a truck leaves.
    const owed = item.remaining ?? Math.max(0, item.quantity - shipped);
    cells.remaining = Math.max(0, owed - cells.shelf);
    for (const stage of SPOILED_STAGES) cells[stage] = item.counts[stage] ?? 0;
    return cells;
}

/** Σ of the cells shown; a column every part leaves empty stays empty. */
export function sumCells(parts: readonly Cells[], columns: readonly BoardColumn[]): Cells {
    const out: Cells = {};
    for (const { key } of columns) {
        const shown = parts.map((cells) => cells[key]).filter((n): n is number => n != null);
        out[key] = shown.length > 0 ? shown.reduce((sum, n) => sum + n, 0) : null;
    }
    return out;
}

function articleLines(order: Order): ArticleLine[] {
    return order.items.map((item) => ({
        key: `${order.id}:${item.battery_id}`,
        order,
        item,
        cells: lineCells(order, item),
    }));
}

/** «Усі замовлення»: the orders in the queue's order, as the server sends them. */
export function orderRows(orders: readonly Order[], columns: readonly BoardColumn[]): OrderRow[] {
    return orders.map((order) => {
        const lines = articleLines(order);
        return {
            key: `order-${order.id}`,
            order,
            lines,
            cells: sumCells(
                lines.map((line) => line.cells),
                columns,
            ),
        };
    });
}

/**
 * «За артикулом»: an article across every order in work — how many of one
 * article stand at soldering, without opening six orders — its orders under
 * it in the queue's order. Articles by name, Ukrainian collation, numbers as
 * numbers.
 */
export function articleRows(
    orders: readonly Order[],
    columns: readonly BoardColumn[],
): ArticleRow[] {
    const byArticle = new Map<number, { first: OrderItem; lines: ArticleLine[] }>();
    for (const order of orders) {
        for (const line of articleLines(order)) {
            const group = byArticle.get(line.item.battery_id);
            if (group) group.lines.push(line);
            else byArticle.set(line.item.battery_id, { first: line.item, lines: [line] });
        }
    }
    return [...byArticle.entries()]
        .map(([batteryId, { first, lines }]) => ({
            key: `article-${batteryId}`,
            batteryId,
            article: first.article,
            displayName: first.display_name,
            lines,
            cells: sumCells(
                lines.map((line) => line.cells),
                columns,
            ),
        }))
        .sort((a, b) => a.article.localeCompare(b.article, 'uk', { numeric: true }));
}

/** The order's name as the director writes it: the customer's number, else «№ id». */
export const orderName = (order: Pick<Order, 'id' | 'external_number'>): string =>
    order.external_number?.trim() || `№ ${order.id}`;

/** «≈ 14.11», «готово», «дата невідома» — the date in two words; the sentence is on expand. */
export function etaShort(eta: OrderEta | null | undefined): string | null {
    if (!eta) return null;
    if (eta.state === 'done') return 'готово';
    if (eta.state === 'unknown') return 'дата невідома';
    const [, month, day] = eta.at.split('-');
    return `≈ ${day}.${month}`;
}

/** The stock in one word; what is missing is named in full on expand. */
export function stockShort(stock: StockAnswer | null | undefined): string | null {
    if (!stock) return null;
    if (stock.status === 'ok') return 'складу вистачає';
    if (stock.status === 'short') return 'не вистачає';
    return 'склад не перевірено';
}

/**
 * A pack's stage in the board's words: a stage the bar names takes the bar's
 * word («Холдер», «ВТК»), so the column a reader came from and the stage of
 * the packs under it are one word; the rest keep the unit words.
 */
export function packStageWord(stage: string): string {
    return isBarStage(stage) ? STAGE_LOOK[stage].word : unitStageLabel(stage);
}
