import type { BadgeTone } from '@/components/ui';
import type { CancelKind, Order, OrderItem, OrderStatus } from '@/api/orders.api';

/**
 * The words of «Замовлення» («У-2», 02.10.2026) that the screens share.
 *
 * What an order is called on screen is «№ 12» — the id, short enough to say
 * over the phone. `order_number` (ORD-00012) stays for the export and the
 * day file, where a column of bare numbers would be read as quantities.
 */

export const STATUS_WORDS: Record<OrderStatus, string> = {
    placed: 'У роботі',
    shipped: 'Відвантажено',
    cancelled: 'Скасовано',
};

export const STATUS_TONES: Record<OrderStatus, BadgeTone> = {
    placed: 'info',
    shipped: 'success',
    cancelled: 'neutral',
};

/** The chips of the list, in the order the plant reads them. */
export const STATUS_ORDER: OrderStatus[] = ['placed', 'shipped', 'cancelled'];

/**
 * Why an order is cancelled («ЗВ-9»), in the order the question offers them.
 * The first three are the server's own sentences, which it writes as the
 * reason when the person adds nothing; «Інше» is refused without a reason.
 */
export const CANCEL_KIND_WORDS: Record<CancelKind, string> = {
    mistake: 'Помилка при введенні',
    customer: 'Клієнт відмовився',
    replaced: 'Замінено іншим замовленням',
    other: 'Інше',
};
export const CANCEL_KINDS: CancelKind[] = ['mistake', 'customer', 'replaced', 'other'];

export const orderTitle = (order: Pick<Order, 'id'>): string => `№ ${order.id}`;

/** «1 500» — a quantity a person reads at arm's length. */
export const pieces = (n: number): string => n.toLocaleString('uk-UA');

/** «3S4P × 1 500, 8S4P × 200» — the order in one line. */
export function itemsLine(items: OrderItem[]): string {
    return items.map((item) => `${item.article} × ${pieces(item.quantity)}`).join(', ');
}

/** A due date gone by on an order still in work — drawn in danger. */
export function isOverdue(order: Pick<Order, 'status' | 'due_date'>, today: string): boolean {
    return order.status === 'placed' && order.due_date !== null && order.due_date < today;
}

/**
 * The stage columns of the order page, in the order a pack moves through them.
 *
 * The three after «Готово» are the spoiled ones: they are counted and shown,
 * never counted as made.
 */
export const FLOW_STAGES = ['printed', 'assembled', 'welded', 'soldered', 'ready'] as const;
export const SPOILED_STAGES = ['defect', 'scrapped', 'discarded'] as const;

export const FILE_KIND_WORDS = { invoice: 'Накладна', other: 'Документ', waybill: 'ТТН' } as const;

/** «1,2 МБ» / «340 КБ» — the size beside a file. */
export function fileSize(bytes: number): string {
    if (bytes >= 1024 * 1024) {
        return `${(bytes / (1024 * 1024)).toLocaleString('uk-UA', { maximumFractionDigits: 1 })} МБ`;
    }
    return `${Math.max(1, Math.round(bytes / 1024))} КБ`;
}
