import type {
    Order,
    OrderArticle,
    OrderDetail,
    OrderItem,
    StockAnswer,
    StockLine,
} from '@/api/orders.api';

/** Order fixtures for the «Замовлення» tests («У-2») — the shapes `order_reads.py` answers. */

export function orderItem(overrides: Partial<OrderItem> = {}): OrderItem {
    return {
        battery_id: 7,
        article: 'PRO-3S4P-21700-EVE50E',
        display_name: '3S4P EVE 50E',
        quantity: 1500,
        counts: {},
        made: 0,
        ready: 0,
        ...overrides,
    };
}

export function stockLine(overrides: Partial<StockLine> = {}): StockLine {
    return {
        material_id: 3,
        name: 'Балансувальний провід',
        unit: 'шт',
        needed: 3000,
        written_off: 0,
        in_stock: 5000,
        reserved: 0,
        short: 0,
        ...overrides,
    };
}

/** A green answer by default; pass `status: 'short'` with short lines for the red one. */
export function stockAnswer(overrides: Partial<StockAnswer> = {}): StockAnswer {
    return {
        status: 'ok',
        lines: [stockLine()],
        missing: [],
        short_words: '',
        sentence: 'Складу вистачає',
        ...overrides,
    };
}

export function order(overrides: Partial<Order> = {}): Order {
    return {
        id: 12,
        order_number: 'ORD-00012',
        status: 'placed',
        customer: 'ТОВ «Дніпро-Енерго»',
        external_number: null,
        placed_by_name: 'Мельник Олег',
        placed_at: '2026-10-01T09:15:00+03:00',
        due_date: '2026-10-20',
        note: '',
        shipped_at: null,
        shipped_by_name: null,
        cancelled_at: null,
        cancelled_by_name: null,
        cancel_reason: null,
        stock_status: 'ok',
        shortage_note: null,
        shortage_eta: null,
        stock: stockAnswer(),
        items: [orderItem()],
        total: 1500,
        made: 0,
        ready: 0,
        ...overrides,
    };
}

export function orderDetail(overrides: Partial<OrderDetail> = {}): OrderDetail {
    return {
        ...order(),
        revisions: [
            {
                revision: 0,
                changed_by_name: 'Мельник Олег',
                changed_at: '2026-10-01T09:15:00+03:00',
                lines: [],
                note: null,
            },
        ],
        files: [],
        arrivals: [],
        acts: { may_edit: true, may_cancel: true, may_ship: false, ship_refusal: null },
        ...overrides,
    };
}

export function orderArticle(overrides: Partial<OrderArticle> = {}): OrderArticle {
    return {
        id: 7,
        name: 'PRO-3S4P-21700-EVE50E',
        display_name: '3S4P EVE 50E',
        cell_code: 'EVE50E',
        manufacturer: 'EVE',
        cells_series: 3,
        cells_parallel: 4,
        media: { photo: null, model3d: null, model3d_thumb: null },
        ...overrides,
    };
}
