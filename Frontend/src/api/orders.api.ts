import { z } from 'zod';

import { CatalogMediaSchema } from '@/api/catalog.api';
import { api } from '@/api/client';
import { ProductivityPersonSchema, WorkStageSchema } from '@/api/productivity.api';
import { validate, validateList } from '@/api/validate';
import { BatteryColorSchema } from '@/lib/batteryColor';

/**
 * «Замовлення» — the orders from Dnipro («У-2», 02.10.2026), as
 * `services/order_reads.py` answers them.
 *
 * Nothing about progress is a stored counter: `made` and `ready` are the
 * order's own packs read from the scan log at the moment of the request, so
 * the numbers the partner reads are the floor's and nobody types them. The
 * words of a correction («3S4P: 10 → 12 шт») come composed from the server in
 * `lines` — the panel draws them and never rewords them, so the screen and the
 * Telegram message cannot say it differently.
 */

export const OrderStatusSchema = z.enum(['placed', 'shipped', 'cancelled']);
export type OrderStatus = z.infer<typeof OrderStatusSchema>;

/**
 * What `GET /orders?status=` selects by («ЗВ-9»): the three statuses, and the
 * archive of both closed ones. An archived order keeps its own `status`.
 */
export type OrderListStatus = OrderStatus | 'archived';

/** «Чому скасовано» («ЗВ-9»); `other` is the one that needs words of its own. */
export const CancelKindSchema = z.enum(['mistake', 'customer', 'replaced', 'other']);
export type CancelKind = z.infer<typeof CancelKindSchema>;

/** What narrows a closed list and its xlsx; «У роботі» is never narrowed. */
export interface OrderFilter {
    /** A number, a customer, an article or words of the reason, up to 200 characters. */
    q?: string;
    /** YYYY-MM-DD, both days counted. */
    date_from?: string;
    date_to?: string;
}

export const OrderCountsSchema = z.object({
    placed: z.number().int(),
    shipped: z.number().int(),
    cancelled: z.number().int(),
    archived: z.number().int(),
    /** The caller's own drafts («ЗВ-8»). */
    drafts: z.number().int(),
});
export type OrderCounts = z.infer<typeof OrderCountsSchema>;

/**
 * The bar by stage («ЗВ-2a», `core/eta.StageBar.view`): packs per ticked stage,
 * capped per article at the quantity. `done` + the `waiting` segments + `idle`
 * sum exactly to `quantity`; the screen draws them and adds nothing up.
 */
export const OrderBarSchema = z.object({
    quantity: z.number().int(),
    /** Through the last ticked stage. */
    done: z.number().int(),
    /** Most finished first: past `stage`, not yet past `next`. */
    waiting: z.array(z.object({ stage: z.string(), next: z.string(), packs: z.number().int() })),
    /** Before the first ticked stage — «Не розпочато». */
    idle: z.number().int(),
    /** Packs past each ticked stage, capped, in the line's order. */
    passed: z.record(z.string(), z.number().int()),
    /** «ЗВ-1»: the sent packs — the far-left part of `done`, never more than it.
        Absent from an older server. */
    shipped: z.number().int().optional(),
    /** «ЗВ-3»: the packed packs inside `done`, ticked or not — the packing part.
        Absent from an older server. */
    packed: z.number().int().optional(),
});
export type OrderBar = z.infer<typeof OrderBarSchema>;

/**
 * A stage the date is walked over: the four work stages, then packing
 * («ЗВ-3») while it is ticked. A stage-keyed field of the per-article minutes
 * names packing only then, so it is an object with `packed` optional — a
 * record over five would refuse every answer from before.
 */
export const EtaStageCodeSchema = z.enum(['assembled', 'welded', 'soldered', 'testing', 'packed']);
export type EtaStageCode = z.infer<typeof EtaStageCodeSchema>;

export const OrderItemSchema = z.object({
    /** «ЗВ-1»: the row's own id — what a shipment line names. Absent from an older server. */
    item_id: z.number().int().optional(),
    battery_id: z.number().int(),
    /** The article as the label prints it — what both sides call the battery. */
    article: z.string(),
    display_name: z.string().nullable(),
    quantity: z.number().int(),
    /** Packs of this article on this order, per stage. */
    counts: z.record(z.string(), z.number().int()),
    /** Every stage but the spoiled ones: what a quantity cannot drop below. */
    made: z.number().int(),
    /** Through «ВТК». */
    ready: z.number().int(),
    /** «ЗВ-3»: packs at «Упаковано», ticked or not; absent from an older server. */
    packed: z.number().int().optional(),
    /** Packs past each stage, cumulative — a ready pack was welded too («У-3»). */
    passed: z.record(WorkStageSchema, z.number().int()).optional(),
    /** The row's percent: the mean of the ticked stages' capped shares. */
    percent: z.number().optional(),
    /** «ЗВ-2a»: absent from an older server — then the single bar of «У-3». */
    bar: OrderBarSchema.optional(),
    stage_percent: z.record(z.string(), z.number()).optional(),
    /** «ЗВ-1», derived and never stored: Σ the live shipments of this article. */
    shipped: z.number().int().optional(),
    /** Ready but not sent, never below 0 (a route that grew after a shipment). */
    on_shelf: z.number().int().optional(),
    /** Ordered but not sent. */
    remaining: z.number().int().optional(),
    /** What one truck may take now: the smaller of the shelf and what is owed. */
    sendable: z.number().int().optional(),
});
export type OrderItem = z.infer<typeof OrderItemSchema>;

const StandardTimeSchema = z.object({ minutes: z.number(), measured: z.boolean() }).nullable();

/** Each row's standard minutes per stage — the week's medians («У-3a»). */
export const ArticleTimesSchema = z.object({
    battery_id: z.number().int(),
    stages: z.object({
        assembled: StandardTimeSchema,
        welded: StandardTimeSchema,
        soldered: StandardTimeSchema,
        testing: StandardTimeSchema,
        packed: StandardTimeSchema.optional(),
    }),
});
export type ArticleTimes = z.infer<typeof ArticleTimesSchema>;

export const EtaStageSchema = z.object({
    stage: EtaStageCodeSchema,
    packs_left: z.number().int(),
    work_seconds: z.number(),
    ahead_seconds: z.number(),
    output_seconds_a_day: z.number(),
    packs_a_day: z.number().nullable(),
    days: z.number(),
});
export type EtaStage = z.infer<typeof EtaStageSchema>;

/**
 * When an order will be through «ВТК», by the week's tempo of each article and
 * the orders ahead of it («У-3a»). Three shapes: every pack done, a stage
 * nobody has timed yet (no date is said), or the date with its basis.
 */
export const OrderEtaSchema = z.discriminatedUnion('state', [
    z.object({
        state: z.literal('done'),
        articles: z.array(ArticleTimesSchema),
        /** «ЗВ-0a»: the last ticked stage when it is not «ВТК»; absent on the full route. */
        last: EtaStageCodeSchema.optional(),
    }),
    z.object({
        state: z.literal('unknown'),
        unknown_stage: EtaStageCodeSchema,
        articles: z.array(ArticleTimesSchema),
        /** The ids of the orders before it in the queue — «№ 11, № 9». */
        ahead: z.array(z.number().int()),
    }),
    z.object({
        state: z.literal('estimate'),
        days: z.number(),
        hours: z.number(),
        at: z.string(),
        bottleneck: EtaStageCodeSchema,
        stages: z.array(EtaStageSchema),
        articles: z.array(ArticleTimesSchema),
        /** The ids of the orders before it in the queue — «№ 11, № 9». */
        ahead: z.array(z.number().int()),
        /**
         * «У-9b», a draft only: the earliest term at which it is in time and
         * pushes nobody past theirs; absent when the term is already clean or unset.
         */
        clean_due: z.string().optional(),
    }),
]);
export type OrderEta = z.infer<typeof OrderEtaSchema>;

export const OrderRevisionSchema = z.object({
    revision: z.number().int(),
    changed_by_name: z.string(),
    changed_at: z.string().nullable(),
    lines: z.array(z.string()),
    note: z.string().nullable(),
});
export type OrderRevision = z.infer<typeof OrderRevisionSchema>;

/** One component of an order against the shelf («У-6»), in the material's own unit. */
export const StockLineSchema = z.object({
    material_id: z.number().int(),
    name: z.string(),
    unit: z.string(),
    needed: z.number(),
    /** What the scans already took off the shelf for this order («У-7»). */
    written_off: z.number(),
    in_stock: z.number(),
    /** What the other orders in work still need of it. */
    reserved: z.number(),
    short: z.number(),
});
export type StockLine = z.infer<typeof StockLineSchema>;

/**
 * Whether the shelf holds what an order needs. `sentence` is the server's one
 * line — the form, the list and the order page draw it and never reword it.
 */
export const StockAnswerSchema = z.object({
    status: z.enum(['ok', 'short', 'unknown']),
    lines: z.array(StockLineSchema),
    /** Articles whose card has no components, so nothing could be checked for them. */
    missing: z.array(z.string()),
    short_words: z.string(),
    sentence: z.string(),
    /**
     * «Ж-10» E5: some card was counted by its cells line alone (S × P of the
     * article), so only the cells were checked. Optional: an answer stored
     * before the field existed, or an older server's, still parses.
     */
    partial: z.boolean().optional(),
});
export type StockAnswer = z.infer<typeof StockAnswerSchema>;

/** «У-9b»: an order in work that the draft would push past its own term. */
export const DraftLateSchema = z.object({
    id: z.number().int(),
    at: z.string(),
    due_date: z.string(),
});

/** «У-9b»: where the draft stands among the orders in work. */
export const DraftQueueSchema = z.object({
    ahead: z.array(z.number().int()),
    late: z.array(DraftLateSchema),
});
export type DraftQueue = z.infer<typeof DraftQueueSchema>;

/**
 * The answer of `POST /orders/check`: the shelf as before, and since «У-9b»
 * the draft's date and its place in the queue — optional, so an older server
 * answers the shelf alone and the form draws no date.
 */
export const OrderCheckSchema = StockAnswerSchema.extend({
    eta: OrderEtaSchema.nullable().optional(),
    queue: DraftQueueSchema.optional(),
});
export type OrderCheck = z.infer<typeof OrderCheckSchema>;

/**
 * «ЗВ-5» (P-183): the order's own «Етапи зі сканером» — one tick per kind of
 * table, in the line's order. What a table requires of the order's packs, when
 * a pack is ready, the bar and the date all follow these. `packing` defaults
 * to unticked, as the server stores it on a new order.
 */
export const OrderRouteSchema = z.object({
    assembly: z.boolean(),
    welding: z.boolean(),
    soldering: z.boolean(),
    testing: z.boolean(),
    packing: z.boolean().default(false),
});
export type OrderRoute = z.infer<typeof OrderRouteSchema>;

/** A new order's ticks, and an older server's answer: the four work stages, «Пакування» not. */
export const FULL_LINE: OrderRoute = {
    assembly: true,
    welding: true,
    soldering: true,
    testing: true,
    packing: false,
};

export const OrderSchema = z.object({
    id: z.number().int(),
    order_number: z.string().nullable(),
    status: OrderStatusSchema,
    customer: z.string(),
    external_number: z.string().nullable(),
    placed_by_name: z.string(),
    placed_at: z.string().nullable(),
    due_date: z.string().nullable(),
    note: z.string(),
    shipped_at: z.string().nullable(),
    shipped_by_name: z.string().nullable(),
    cancelled_at: z.string().nullable(),
    cancelled_by_name: z.string().nullable(),
    cancel_reason: z.string().nullable(),
    /** The answer stored at the last placement or correction — the latch of the two notices. */
    stock_status: z.enum(['ok', 'short', 'unknown']),
    /** «Довеземо до»: the placer's word on the missing parts. */
    shortage_note: z.string().nullable(),
    shortage_eta: z.string().nullable(),
    /** The live answer; null once the order is shipped or cancelled. */
    stock: StockAnswerSchema.nullable(),
    items: z.array(OrderItemSchema),
    total: z.number().int(),
    made: z.number().int(),
    ready: z.number().int(),
    /** «ЗВ-3»: Σ the articles' packed packs; absent from an older server. */
    packed: z.number().int().optional(),
    /** The list's line under a corrected order; absent on the order page. */
    last_revision: OrderRevisionSchema.nullable().optional(),
    /** The bar («У-3»): Σ each pack's stage weight over Σ ordered. */
    percent: z.number().optional(),
    passed: z.record(WorkStageSchema, z.number().int()).optional(),
    /** The packs outside the bar: «брак», «списано», thrown-away labels. */
    spoiled: z.record(z.string(), z.number().int()).optional(),
    /** Null once the order is shipped or cancelled. */
    eta: OrderEtaSchema.nullable().optional(),
    /** «ЗВ-0a»: the unit stage readiness is counted by — the last ticked stage, or the
        stage a shipped order went out at. Absent from an older server, which counted by
        «ВТК» on the full route — `readiness()` says so. */
    ready_stage: z.string().optional(),
    ready_stage_word: z.string().optional(),
    /** All four stages are scanned: the bar is the old quarter-a-stage bar. */
    route_full: z.boolean().optional(),
    /** The stage a shipped order was counted ready by; null before the shipment. */
    shipped_stage: z.string().nullable().optional(),
    /** «ЗВ-2a»: the ticked stages in code, and in words — «Збірка · ВТК» (`Route.words`). */
    route_stages: z.array(z.string()).optional(),
    route_words: z.string().optional(),
    /** The stages nobody scans, in the same words; empty on the full route. */
    unscanned_words: z.string().optional(),
    /** «ЗВ-5»: the order's five ticks; absent from an older server — `orderRoute()` says the line. */
    route: OrderRouteSchema.optional(),
    /** The order's bar by stage and each ticked stage's share; absent from an older server. */
    bar: OrderBarSchema.optional(),
    stage_percent: z.record(z.string(), z.number()).optional(),
    /** «ЗВ-1»: the sums over the articles; absent from an older server. */
    shipped: z.number().int().optional(),
    on_shelf: z.number().int().optional(),
    remaining: z.number().int().optional(),
    /** «ЗВ-9»: null on an order in work and on one cancelled before the kinds.
        This and the five below are absent from an older server. */
    cancel_kind: CancelKindSchema.nullable().optional(),
    /** Closed by hand with something not sent: the reason, and what stayed. */
    closed_short: z.boolean().optional(),
    close_reason: z.string().nullable().optional(),
    unsent: z
        .array(
            z.object({
                item_id: z.number().int(),
                article: z.string(),
                quantity: z.number().int(),
            }),
        )
        .optional(),
    archived_at: z.string().nullable().optional(),
    archived_by_name: z.string().nullable().optional(),
});
export type Order = z.infer<typeof OrderSchema>;

/** «ЗВ-0a»: what an order's readiness is counted by, with an older server's answer
    filled in — it scanned at all four stages and counted by «ВТК». */
export function readiness(order: Order): {
    stage: string;
    word: string;
    full: boolean;
    shippedStage: string | null;
} {
    return {
        stage: order.ready_stage ?? 'ready',
        word: order.ready_stage_word ?? 'ВТК',
        full: order.route_full ?? true,
        shippedStage: order.shipped_stage ?? null,
    };
}

/** «ЗВ-5»: the ticks an order is read by — its own, or the whole line from an older server. */
export const orderRoute = (order: Pick<Order, 'route'>): OrderRoute => order.route ?? FULL_LINE;

export const OrderFileSchema = z.object({
    id: z.number().int(),
    /** «ЗВ-6»: 'waybill' is a truck's scan, listed under its truck. */
    kind: z.enum(['invoice', 'other', 'waybill']),
    /** The truck a waybill scan belongs to; null for the order's own papers. */
    truck_id: z.number().int().nullable().optional(),
    filename: z.string(),
    content_type: z.string(),
    size_bytes: z.number().int(),
    uploaded_by_name: z.string(),
    uploaded_at: z.string().nullable(),
    /**
     * «ЗВ-16»: a waybill scan taken off with its reason. It stays listed, struck
     * through; absent from an older server, which deleted it instead.
     */
    voided_at: z.string().nullish(),
    voided_by_name: z.string().nullish(),
    void_reason: z.string().nullish(),
});
export type OrderFile = z.infer<typeof OrderFileSchema>;

/** What this viewer may do, decided by the server so the page keeps no copy of the rule. */
export const OrderActsSchema = z.object({
    may_edit: z.boolean(),
    may_cancel: z.boolean(),
    may_ship: z.boolean(),
    /** The sentence beside a greyed «Відвантажено»; null when it is not greyed. */
    ship_refusal: z.string().nullable(),
    /** «ЗВ-1»: a truck may leave now. Absent from an older server — then «Відвантажено». */
    may_send: z.boolean().optional(),
    /** Why nothing can leave now, in the server's words; null otherwise. */
    send_refusal: z.string().nullable().optional(),
    /** «Скасувати» on a shipment row. */
    may_void: z.boolean().optional(),
    /** «ЗВ-6»: a truck's waybill number and scans may be added — either right, not cancelled. */
    may_waybill: z.boolean().optional(),
    /** «Видалити файл» on a waybill scan — only while the order is in work. */
    may_delete_waybill_file: z.boolean().optional(),
    /** «ЗВ-7»: «Продовжити замовлення» on a shipped order — `MANAGE_ORDERS`. */
    may_continue: z.boolean().optional(),
    /** «ЗВ-9»: «Закрити замовлення», and the server's sentence while nothing has been sent. */
    may_close: z.boolean().optional(),
    close_refusal: z.string().nullable().optional(),
    /** «В архів» and «Повернути з архіву»: one of the two, on a closed order only. */
    may_archive: z.boolean().optional(),
    may_unarchive: z.boolean().optional(),
});
export type OrderActs = z.infer<typeof OrderActsSchema>;

/** A delivery the warehouse booked «до замовлення». */
export const OrderArrivalSchema = z.object({
    id: z.number().int(),
    material: z.string(),
    unit: z.string(),
    amount: z.number(),
    comment: z.string().nullable(),
    at: z.string().nullable(),
});
export type OrderArrival = z.infer<typeof OrderArrivalSchema>;

/** One article of one truck («ЗВ-1»); a voided row stays and says who voided it and why. */
export const OrderShipmentSchema = z.object({
    id: z.number().int(),
    /** «ЗВ-6»: the truck the row left on; absent from an older server. */
    truck_id: z.number().int().optional(),
    truck_number: z.number().int().nullable().optional(),
    item_id: z.number().int(),
    article: z.string(),
    quantity: z.number().int(),
    shipped_at: z.string().nullable(),
    shipped_by_name: z.string(),
    note: z.string().nullable(),
    voided_at: z.string().nullable(),
    voided_by_name: z.string().nullable(),
    void_reason: z.string().nullable(),
});
export type OrderShipment = z.infer<typeof OrderShipmentSchema>;

/** «ЗВ-6»: one truck — its number in the order, its rows, its note and its waybill. */
export const OrderTruckSchema = z.object({
    id: z.number().int(),
    number: z.number().int(),
    sent_at: z.string().nullable(),
    sent_by_name: z.string(),
    note: z.string().nullable(),
    waybill_number: z.string().nullable(),
    waybill_by_name: z.string().nullable(),
    waybill_at: z.string().nullable(),
    /** Every row voided: the truck reads «Відправку № k скасовано» and keeps its waybill. */
    voided: z.boolean(),
    rows: z.array(OrderShipmentSchema),
    files: z.array(OrderFileSchema),
});
export type OrderTruck = z.infer<typeof OrderTruckSchema>;

export const OrderDetailSchema = OrderSchema.extend({
    revisions: z.array(OrderRevisionSchema),
    files: z.array(OrderFileSchema),
    arrivals: z.array(OrderArrivalSchema),
    acts: OrderActsSchema,
    /** «Хто робив» — the plant's to read; null for the partner. */
    people: z.array(ProductivityPersonSchema).nullable().optional(),
    /** «ЗВ-1»: every shipment row, newest first; absent from an older server. */
    shipments: z.array(OrderShipmentSchema).optional(),
    /** «ЗВ-6»: the same rows drawn by truck, newest first; absent from an older server. */
    trucks: z.array(OrderTruckSchema).optional(),
    /** Live trucks with neither a waybill number nor a scan. */
    without_waybill: z.number().int().optional(),
});
export type OrderDetail = z.infer<typeof OrderDetailSchema>;

/** A battery a new order may name — the catalogue's list is not the partner's to read. */
export const OrderArticleSchema = z.object({
    id: z.number().int(),
    name: z.string(),
    display_name: z.string().nullable(),
    cell_code: z.string().nullable(),
    manufacturer: z.string().nullable(),
    cells_series: z.number().int().nullable(),
    cells_parallel: z.number().int().nullable(),
    media: CatalogMediaSchema,
    /** «Ж-8»: the colour the card is drawn in; null is neutral, absent is an older server. */
    color: BatteryColorSchema.nullable().optional(),
});
export type OrderArticle = z.infer<typeof OrderArticleSchema>;

/** A unit stage as `battery_units.current_stage` stores it — the packs' filter («ЗВ-2»). */
export const UnitStageSchema = z.enum([
    'printed',
    'assembled',
    'welded',
    'soldered',
    'ready',
    'packed',
    'defect',
    'scrapped',
    'discarded',
]);
export type UnitStage = z.infer<typeof UnitStageSchema>;

/**
 * One pack behind an article line of the board «В роботі» («ЗВ-2»): where it
 * stands and when it was last scanned. `person` is sent to a `VIEW_PRODUCTION`
 * holder only — the key is absent for the partner — and is null when nobody
 * was bound to the table; a hidden person reads «приховано» with no id.
 */
export const OrderUnitSchema = z.object({
    serial: z.string(),
    stage: z.string(),
    last_scan_at: z.string().nullable(),
    person: z
        .object({ worker_id: z.number().int().nullable(), full_name: z.string() })
        .nullable()
        .optional(),
});
export type OrderUnit = z.infer<typeof OrderUnitSchema>;

/** A page of those packs, 200 at most, in serial order. */
export const OrderUnitsSchema = z.object({
    item_id: z.number().int(),
    article: z.string(),
    stage: z.string().nullable(),
    page: z.number().int(),
    pages: z.number().int(),
    page_size: z.number().int(),
    total: z.number().int(),
    shows_people: z.boolean(),
    units: z.array(OrderUnitSchema),
});
export type OrderUnits = z.infer<typeof OrderUnitsSchema>;

export interface OrderDraft {
    customer: string;
    external_number: string | null;
    due_date: string | null;
    note: string;
    items: { battery_id: number; quantity: number }[];
    /** «ЗВ-5»: the form's «Етапи зі сканером»; absent, a new order takes the four work stages
        and a correction keeps the ticks it has. */
    route?: OrderRoute;
    /** «У-9b»: the form's UUID for one press — the same token again returns the first order. */
    client_token?: string;
}

/** What the order's own «Файли» block attaches; a waybill scan goes through its truck. */
export type OrderFileKind = 'invoice' | 'other';

/** The route's own ceiling and sentence, so the browser refuses a big file in a second. */
/** The server's ceiling for one paper, 10 MiB since «ЗВ-16» (`ORDER_FILE_MAX_BYTES`). */
export const ORDER_FILE_MAX_BYTES = 10 * 1024 * 1024;
/** The server's own sentence for a waybill scan over it (`order_service.FILE_TOO_BIG`). */
export const FILE_TOO_LARGE = 'Файл більший за 10 МБ. Зменшіть його або сфотографуйте ТТН.';
/** The same for the order's own papers (`order_service.PAPER_TOO_BIG`). */
export const PAPER_TOO_LARGE = 'Файл більший за 10 МБ. Зменшіть його або зробіть PDF.';

interface Envelope {
    status: string;
    data: unknown;
}

/** «ЗВ-6»: the send answer also names the truck it made, so the form sends its scan there. */
interface SentEnvelope extends Envelope {
    truck?: unknown;
}

const SentTruckSchema = z.object({ id: z.number().int(), number: z.number().int() });

const BASE = '/api/v1/orders';

/** Only what was filled in: an empty search is the whole list, not a search for nothing. */
function filterParams(filter: OrderFilter): Record<string, string> {
    const q = filter.q?.trim();
    return {
        ...(q ? { q } : {}),
        ...(filter.date_from ? { date_from: filter.date_from } : {}),
        ...(filter.date_to ? { date_to: filter.date_to } : {}),
    };
}

export const ordersApi = {
    list: async (status: OrderStatus): Promise<Order[]> => {
        const res = await api.get<Envelope>(`${BASE}?status=${status}`);
        return validateList(OrderSchema, res.data ?? [], 'orders');
    },

    /**
     * A page of a closed list («ЗВ-9»), narrowed by the words and the period.
     * The answer carries no total: a full page is followed by another one.
     */
    closedPage: async (
        status: Exclude<OrderListStatus, 'placed'>,
        query: OrderFilter & { limit: number; offset: number },
    ): Promise<Order[]> => {
        const res = await api.get<Envelope>(BASE, {
            params: {
                status,
                ...filterParams(query),
                limit: query.limit,
                offset: query.offset,
            },
        });
        return validateList(OrderSchema, res.data ?? [], 'orders/closed');
    },

    /** The numbers on the list's switch, every one of them in one read («ЗВ-9»). */
    counts: async (): Promise<OrderCounts> => {
        const res = await api.get<Envelope>(`${BASE}/counts`);
        return validate(OrderCountsSchema, res.data, 'orders/counts');
    },

    get: async (id: number): Promise<OrderDetail> => {
        const res = await api.get<Envelope>(`${BASE}/${id}`);
        return validate(OrderDetailSchema, res.data, 'orders/one');
    },

    /** The packs behind one article line of the board («ЗВ-2»), a page of 200, one stage or all. */
    units: async (
        id: number,
        query: { itemId: number; stage: UnitStage | null; page: number },
    ): Promise<OrderUnits> => {
        const res = await api.get<Envelope>(`${BASE}/${id}/units`, {
            params: {
                item_id: query.itemId,
                page: query.page,
                ...(query.stage ? { stage: query.stage } : {}),
            },
        });
        return validate(OrderUnitsSchema, res.data, 'orders/units');
    },

    articles: async (): Promise<OrderArticle[]> => {
        const res = await api.get<Envelope>(`${BASE}/articles`);
        return validateList(OrderArticleSchema, res.data ?? [], 'orders/articles');
    },

    /**
     * «Завод відповідає»: a read — nothing is placed and nothing is held. With
     * the term and the order being corrected it also answers the date and the
     * queue («У-9b»); the form asks it by itself as the lines are typed and
     * passes the query's `signal`, so a newer question aborts the older one
     * («У-9a»). With the form's ticks the date is walked over them («ЗВ-5»).
     */
    checkStock: async (
        items: OrderDraft['items'],
        context?: { due_date?: string | null; order_id?: number; route?: OrderRoute },
        signal?: AbortSignal,
    ): Promise<OrderCheck> => {
        const res = await api.post<Envelope>(
            `${BASE}/check`,
            { items, ...context },
            signal ? { signal } : undefined,
        );
        return validate(OrderCheckSchema, res.data, 'orders/check');
    },

    /** «Замовник»'s suggestions: the customers of the orders not cancelled, newest first («У-9b»). */
    customers: async (): Promise<string[]> => {
        const res = await api.get<Envelope>(`${BASE}/customers`);
        return validate(z.array(z.string()), res.data ?? [], 'orders/customers');
    },

    /** `acknowledge_short` is «Розмістити попри нестачу»; without it a short answer refuses. */
    place: async (draft: OrderDraft, acknowledgeShort = false): Promise<OrderDetail> => {
        const res = await api.post<Envelope>(BASE, {
            ...draft,
            acknowledge_short: acknowledgeShort,
        });
        return validate(OrderDetailSchema, res.data, 'orders/place');
    },

    setShortage: async (
        id: number,
        body: { note: string | null; eta: string | null },
    ): Promise<OrderDetail> => {
        const res = await api.put<Envelope>(`${BASE}/${id}/shortage`, body);
        return validate(OrderDetailSchema, res.data, 'orders/shortage');
    },

    correct: async (
        id: number,
        draft: OrderDraft & { change_note: string | null },
    ): Promise<OrderDetail> => {
        const res = await api.put<Envelope>(`${BASE}/${id}`, draft);
        return validate(OrderDetailSchema, res.data, 'orders/correct');
    },

    /**
     * Without `kind` the server takes «Інше», which is what every cancellation
     * was before the kinds («ЗВ-9»). A listed kind may come with no words: its
     * phrase is then the reason.
     */
    cancel: async (id: number, reason: string, kind?: CancelKind): Promise<OrderDetail> => {
        const res = await api.post<Envelope>(`${BASE}/${id}/cancel`, {
            reason,
            ...(kind ? { kind } : {}),
        });
        return validate(OrderDetailSchema, res.data, 'orders/cancel');
    },

    /** «Закрити замовлення» («ЗВ-9»): closed with something not sent, the reason required. */
    close: async (id: number, reason: string): Promise<OrderDetail> => {
        const res = await api.post<Envelope>(`${BASE}/${id}/close`, { reason });
        return validate(OrderDetailSchema, res.data, 'orders/close');
    },

    /** «В архів»: a closed order leaves the two lists and stays whole in the third. */
    archive: async (id: number): Promise<OrderDetail> => {
        const res = await api.post<Envelope>(`${BASE}/${id}/archive`);
        return validate(OrderDetailSchema, res.data, 'orders/archive');
    },

    unarchive: async (id: number): Promise<OrderDetail> => {
        const res = await api.post<Envelope>(`${BASE}/${id}/unarchive`);
        return validate(OrderDetailSchema, res.data, 'orders/unarchive');
    },

    ship: async (id: number): Promise<OrderDetail> => {
        const res = await api.post<Envelope>(`${BASE}/${id}/ship`);
        return validate(OrderDetailSchema, res.data, 'orders/ship');
    },

    /** «Відправити»: one truck — a count per article, capped by the shelf («ЗВ-1»); the answer
        names the truck («ЗВ-6») its waybill scan is then sent to. */
    sendShipment: async (
        id: number,
        body: {
            lines: { item_id: number; quantity: number }[];
            note: string | null;
            waybill_number?: string | null;
        },
    ): Promise<{ order: OrderDetail; truck: { id: number; number: number } }> => {
        const res = await api.post<SentEnvelope>(`${BASE}/${id}/shipments`, body);
        return {
            order: validate(OrderDetailSchema, res.data, 'orders/shipments'),
            truck: validate(SentTruckSchema, res.truck, 'orders/shipments/truck'),
        };
    },

    /** «Додати ТТН» / «Змінити номер»: a truck's waybill number; null clears it («ЗВ-6»). */
    setWaybill: async (
        id: number,
        truckId: number,
        number: string | null,
    ): Promise<OrderDetail> => {
        const res = await api.put<Envelope>(`${BASE}/${id}/trucks/${truckId}/waybill`, { number });
        return validate(OrderDetailSchema, res.data, 'orders/trucks/waybill');
    },

    /** «Додати файл»: a scan of a truck's waybill, the same 10 MB ceiling as the order's papers. */
    attachWaybill: async (id: number, truckId: number, file: File): Promise<OrderFile> => {
        const res = await api.upload<Envelope>(`${BASE}/${id}/trucks/${truckId}/files`, file, {
            maxBytes: ORDER_FILE_MAX_BYTES,
            tooLarge: FILE_TOO_LARGE,
        });
        return validate(OrderFileSchema, res.data, 'orders/trucks/files');
    },

    downloadWaybill: (id: number, truckId: number, file: Pick<OrderFile, 'id' | 'filename'>) =>
        api.download(`${BASE}/${id}/trucks/${truckId}/files/${file.id}`, file.filename),

    /** «Прибрати» a waybill scan with its reason («ЗВ-16»): kept, struck through, never deleted. */
    voidWaybill: async (
        id: number,
        truckId: number,
        fileId: number,
        reason: string,
    ): Promise<OrderFile> => {
        const res = await api.post<Envelope>(
            `${BASE}/${id}/trucks/${truckId}/files/${fileId}/void`,
            { reason },
        );
        return validate(OrderFileSchema, res.data, 'orders/trucks/files/void');
    },

    /** «Скасувати» a shipment row with its reason; a closed order owed something reopens. */
    voidShipment: async (id: number, shipmentId: number, reason: string): Promise<OrderDetail> => {
        const res = await api.post<Envelope>(`${BASE}/${id}/shipments/${shipmentId}/void`, {
            reason,
        });
        return validate(OrderDetailSchema, res.data, 'orders/shipments/void');
    },

    attach: async (id: number, file: File, kind: OrderFileKind): Promise<OrderFile> => {
        const res = await api.upload<Envelope>(`${BASE}/${id}/files?kind=${kind}`, file, {
            maxBytes: ORDER_FILE_MAX_BYTES,
            tooLarge: PAPER_TOO_LARGE,
        });
        return validate(OrderFileSchema, res.data, 'orders/files');
    },

    download: (id: number, file: OrderFile) =>
        api.download(`${BASE}/${id}/files/${file.id}`, file.filename),

    removeFile: (id: number, fileId: number) => api.delete(`${BASE}/${id}/files/${fileId}`),

    /** «Завантажити xlsx»: a line an order × an article, with the bar and the date, over the
        same filter as the list it was pressed on («ЗВ-9»). */
    exportList: (status: OrderListStatus, filter: OrderFilter = {}) =>
        api.download(`${BASE}/export.xlsx`, 'Замовлення.xlsx', {
            params: { status, ...filterParams(filter) },
        }),
};
