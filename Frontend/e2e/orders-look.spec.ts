import { appendFileSync, mkdirSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test, type Page } from '@playwright/test';

import type { Order, OrderBar, OrderDetail } from '../src/api/orders.api.ts';
import type { RegisterTruck } from '../src/api/shipments.api.ts';
import type { TrendCounts, TrendPeriod } from '../src/api/orderInsight.api.ts';
import { changes } from '../src/features/panel-overview/overviewFixtures.ts';
import { batteryInsight } from '../src/test/batteryInsight.ts';
import {
    orderArticle,
    orderDetail,
    orderItem,
    stockAnswer,
    stockLine,
} from '../src/test/orders.ts';
import { trend, trendCounts } from '../src/test/orderTrend.ts';

/**
 * «ЗВ-8…ЗВ-14»: every screen of «Замовлення» and «Відвантаження» drawn from
 * the real components at the width of the desk (1440) and of a phone (375),
 * with the numbers of the pictures the owner approved. Run by
 * `npm run e2e:fit`; no backend, every `/api/` request is answered here.
 *
 * Each case asserts that the page does not scroll sideways and saves a
 * screenshot to look at. `ORDERS_LOOK_DIR` says where; without it they land in
 * e2e/.output/orders-look (git-ignored).
 */

// Playwright's `locale` does not reach a browser's own time field; this does.
test.use({ launchOptions: { args: ['--lang=uk-UA'] } });

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = process.env.ORDERS_LOOK_DIR?.trim() || path.join(HERE, '.output', 'orders-look');
mkdirSync(OUT, { recursive: true });

const NOW = '2026-12-14T14:05:00+02:00';
/** A fixture that has to be there; a missing one fails the case by name. */
function must<T>(value: T | undefined): T {
    if (value === undefined) throw new Error('a fixture of orders-look is missing');
    return value;
}
const envelope = (data: unknown) => ({ status: 'success', data });

// A test person, not anybody on the plant's books.
const SESSION = {
    status: 'success',
    worker_id: '1001',
    worker_pk: 1,
    full_name: 'Гончар Світлана',
    role: 'super_admin',
    role_label: 'Директор',
    rank: 6,
    permissions: [
        'manage_orders',
        'approve_orders',
        'access_control_panel',
        'view_production',
        'view_floor',
        'manage_system',
    ],
    landing: 'control_panel',
    print_for: 'trade',
    sections: null,
    may_end_trial: true,
    asked_about_trials: false,
    is_external: false,
};

const CARDS = [
    { id: 1, name: 'PRO-3S6P-21700-50S-01', bg: '#1d4ed8' },
    { id: 2, name: 'PRO-8S4P-21700-EVE50E-01', bg: '#15803d' },
    { id: 3, name: 'PRO-8S3P-21700-EVE50E-01', bg: '#15803d' },
    { id: 7, name: 'PRO-3S4P-21700-EVE50PL-01', bg: '#6b7280' },
    { id: 5, name: 'PRO-6S3P-21700-EVE50E-01 (стрлк)', bg: '#b45309' },
];
const card = (id: number) => must(CARDS.find((one) => one.id === id));

interface Row {
    id: number;
    battery: number;
    quantity: number;
    made: number;
    shipped?: number;
    due: string;
    at: string | null;
    external?: string;
}

const UNKNOWN = stockAnswer({
    status: 'unknown',
    lines: [],
    missing: [],
    sentence: 'Склад не перевірено',
});

/** An order whose only ticked stage is the holder, as the plant's five are today. */
function placed({ id, battery, quantity, made, shipped = 0, due, at, external }: Row): Order {
    const bar: OrderBar = {
        quantity,
        done: made,
        waiting: [],
        idle: quantity - made,
        passed: { assembled: made },
        shipped,
        packed: 0,
    };
    const facts = {
        percent: Math.round((1000 * made) / quantity) / 10,
        ready: made,
        bar,
        shipped,
        on_shelf: made - shipped,
        remaining: quantity - shipped,
    };
    return {
        ...orderDetail({
            id,
            order_number: `ORD-${String(id).padStart(5, '0')}`,
            customer: 'ВІМСАП',
            external_number: external ?? null,
            due_date: due,
            placed_at: '2026-12-01T09:15:00+02:00',
            stock_status: 'unknown',
            stock: UNKNOWN,
            route_stages: ['assembled'],
            route_words: 'Збірка',
            unscanned_words: 'Зварювання · Паяння · ВТК',
            ready_stage: 'assembled',
            ready_stage_word: 'Збірка',
            route_full: false,
            stage_percent: { assembled: facts.percent },
            items: [
                orderItem({
                    item_id: id * 10,
                    battery_id: battery,
                    article: card(battery).name,
                    display_name: null,
                    quantity,
                    ...facts,
                }),
            ],
            total: quantity,
            made,
            ...facts,
            eta: at
                ? {
                      state: 'estimate',
                      days: 1,
                      hours: 8,
                      at,
                      bottleneck: 'assembled',
                      stages: [],
                      articles: [],
                      ahead: [],
                  }
                : { state: 'unknown', unknown_stage: 'assembled', articles: [], ahead: [] },
        }),
    };
}

const DUE = '2026-12-31';
const ORDERS: Order[] = [
    placed({
        id: 1,
        battery: 1,
        quantity: 7930,
        made: 7930,
        due: '2026-12-10',
        at: '2026-12-14',
        external: '6-3S6P-50S',
    }),
    placed({ id: 2, battery: 2, quantity: 20500, made: 2173, due: DUE, at: '2026-12-23' }),
    placed({ id: 3, battery: 3, quantity: 12500, made: 5383, due: '2026-12-10', at: '2026-12-28' }),
    placed({
        id: 4,
        battery: 7,
        quantity: 2010,
        made: 1920,
        shipped: 1920,
        due: DUE,
        at: '2026-12-28',
    }),
    placed({ id: 5, battery: 5, quantity: 10000, made: 0, due: DUE, at: null }),
];

/** The same order with every stage ticked: the columns a fuller queue needs. */
const FULL: Order = {
    ...must(ORDERS[1]),
    id: 6,
    external_number: 'DN-881',
    route_stages: ['assembled', 'welded', 'soldered', 'ready'],
    items: [
        {
            ...must(ORDERS[1]?.items[0]),
            item_id: 60,
            bar: {
                quantity: 20500,
                done: 1200,
                waiting: [
                    { stage: 'soldered', next: 'ready', packs: 800 },
                    { stage: 'welded', next: 'soldered', packs: 900 },
                    { stage: 'assembled', next: 'welded', packs: 1400 },
                ],
                idle: 16200,
                passed: { assembled: 4300, welded: 2900, soldered: 2000, ready: 1200 },
                shipped: 0,
                packed: 0,
            },
        },
    ],
};

const DAY: Record<number, TrendCounts> = {
    1: trendCounts({ now: 0, last_worked: { date: '2026-12-12', count: 12, whole: 30 } }),
    2: trendCounts({ now: 320, last_worked: { date: '2026-12-12', count: 286, whole: 400 } }),
    3: trendCounts({ now: 410, last_worked: { date: '2026-12-12', count: 436, whole: 880 } }),
    4: trendCounts({ now: 45, last_worked: { date: '2026-12-12', count: 0, whole: 0 } }),
    5: trendCounts({ now: 0, last_worked: { date: '2026-12-12', count: 0, whole: 0 } }),
    6: trendCounts({ now: 320, last_worked: { date: '2026-12-12', count: 286, whole: 400 } }),
};
const PLANT: Record<TrendPeriod, TrendCounts> = {
    day: trendCounts(),
    week: trendCounts({ now: 775, prev: 1180, prev_whole: 6240, last_worked: null }),
    month: trendCounts({ now: 11860, prev: 10420, prev_whole: 23900, last_worked: null }),
};
const trendOf = (period: TrendPeriod, orders: readonly Order[]) =>
    trend({
        period,
        plant: PLANT[period],
        orders: orders.map((one) => ({
            order_id: one.id,
            ...must(DAY[one.id]),
            items: one.items.map((item) => ({
                item_id: must(item.item_id),
                battery_id: item.battery_id,
                article: item.article,
                ...must(DAY[one.id]),
            })),
        })),
    });

const ACTS = {
    may_edit: true,
    may_cancel: true,
    may_ship: true,
    ship_refusal: null,
    may_send: true,
    send_refusal: null,
    may_void: true,
    may_waybill: true,
    may_delete_waybill_file: true,
    may_continue: false,
    may_close: true,
    close_refusal: null,
    may_archive: false,
};
const SHIPMENT = {
    id: 102,
    truck_id: 52,
    truck_number: 2,
    item_id: 40,
    article: card(7).name,
    quantity: 1920,
    shipped_at: '2026-12-14T13:55:00+02:00',
    shipped_by_name: 'Керівник зміни',
    note: null,
    voided_at: null,
    voided_by_name: null,
    void_reason: null,
};
const VOIDED = {
    ...SHIPMENT,
    id: 101,
    truck_id: 51,
    truck_number: 1,
    shipped_at: '2026-12-14T13:52:00+02:00',
    voided_at: '2026-12-14T13:54:00+02:00',
    voided_by_name: 'Керівник зміни',
    void_reason: 'невірні дані',
};
const TRUCK = {
    sent_by_name: 'Керівник зміни',
    note: null,
    waybill_number: null,
    waybill_by_name: null,
    waybill_at: null,
    files: [],
};
const DETAIL = {
    ...(ORDERS[3] as OrderDetail),
    acts: ACTS,
    shipments: [SHIPMENT, VOIDED],
    trucks: [
        {
            ...TRUCK,
            id: 52,
            number: 2,
            sent_at: SHIPMENT.shipped_at,
            voided: false,
            rows: [SHIPMENT],
        },
        { ...TRUCK, id: 51, number: 1, sent_at: VOIDED.shipped_at, voided: true, rows: [VOIDED] },
    ],
    without_waybill: 1,
};

const registerTruck = (over: Partial<RegisterTruck>): RegisterTruck => ({
    id: 52,
    number: 2,
    sent_at: SHIPMENT.shipped_at,
    sent_by_name: 'Керівник зміни',
    note: null,
    waybill_number: null,
    scans: 0,
    rows: [{ shipment_id: 102, item_id: 40, battery_id: 7, article: card(7).name, quantity: 1920 }],
    voided_rows: [],
    total: 1920,
    voided: false,
    order: {
        id: 4,
        order_number: 'ORD-00004',
        customer: 'ВІМСАП',
        external_number: null,
        status: 'placed',
    },
    ...over,
});
const REGISTER = {
    trucks: [
        registerTruck({}),
        registerTruck({
            id: 51,
            number: 1,
            sent_at: VOIDED.shipped_at,
            rows: [],
            voided_rows: [
                {
                    shipment_id: 101,
                    item_id: 40,
                    battery_id: 7,
                    article: card(7).name,
                    quantity: 1920,
                    voided_at: VOIDED.voided_at,
                    voided_by_name: VOIDED.voided_by_name,
                    void_reason: VOIDED.void_reason,
                },
            ],
            total: 0,
            voided: true,
        }),
        registerTruck({
            id: 40,
            number: 1,
            sent_at: '2026-12-11T16:45:00+02:00',
            waybill_number: '20451234567890',
            scans: 1,
            rows: [
                {
                    shipment_id: 90,
                    item_id: 91,
                    battery_id: 1,
                    article: card(1).name,
                    quantity: 600,
                },
            ],
            total: 600,
            order: {
                id: 9,
                order_number: 'ORD-00009',
                customer: 'ВІМСАП',
                external_number: null,
                status: 'shipped',
            },
        }),
    ],
    summary: { trucks: 2, pieces: 2520, without_waybill: 1 },
    next_cursor: null,
    period_default: true,
    date_from: '2026-09-16',
    date_to: null,
};

const SHIPPED: Order[] = [
    {
        ...must(ORDERS[3]),
        status: 'shipped',
        closed_short: true,
        close_reason: 'Замовник прийняв 1 920 шт, решту не чекає',
        unsent: [{ item_id: 40, article: card(7).name, quantity: 90 }],
        shipped_at: '2026-12-14T14:20:00+02:00',
        shipped_by_name: 'Керівник зміни',
        eta: null,
    },
    {
        ...placed({
            id: 9,
            battery: 1,
            quantity: 600,
            made: 600,
            shipped: 600,
            due: '2026-12-12',
            at: null,
        }),
        status: 'shipped',
        closed_short: false,
        shipped_at: '2026-12-11T16:45:00+02:00',
        shipped_by_name: 'Керівник зміни',
        eta: null,
    },
];
const CANCELLED: Order[] = [
    {
        ...placed({ id: 8, battery: 3, quantity: 1200, made: 0, due: DUE, at: null }),
        status: 'cancelled',
        cancel_kind: 'mistake',
        cancelled_at: '2026-12-12T10:12:00+02:00',
        cancelled_by_name: 'Керівник зміни',
        eta: null,
    },
    {
        ...placed({ id: 7, battery: 2, quantity: 500, made: 140, due: DUE, at: null }),
        status: 'cancelled',
        cancel_kind: 'other',
        cancel_reason: 'замовник переніс партію на наступний рік',
        cancelled_at: '2026-12-09T15:30:00+02:00',
        cancelled_by_name: 'Керівник зміни',
        eta: null,
    },
];
const ARCHIVED: Order[] = [
    {
        ...must(SHIPPED[1]),
        archived_at: '2026-12-13T11:00:00+02:00',
        archived_by_name: 'Керівник зміни',
    },
];

const DRAFTS = [
    {
        token: 'kept-1',
        updated_at: '2026-12-14T13:40:00+02:00',
        customer: 'ВІМСАП',
        items: 'PRO-8S4P-21700-EVE50E-01 × 1 500, PRO-3S6P-21700-50S-01 × 800',
        total: 2300,
        due: '2027-01-31',
    },
    {
        token: 'kept-2',
        updated_at: '2026-12-12T16:05:00+02:00',
        customer: '',
        items: 'PRO-3S4P-21700-EVE50PL-01 × 400',
        total: 400,
        due: null,
    },
];

const FULL_STOCK = batteryInsight({
    stock: {
        why: null,
        data: stockAnswer({
            lines: [
                stockLine({
                    material_id: 1,
                    name: 'Комірка EVE 50PL',
                    needed: 12,
                    in_stock: 9600,
                    reserved: 1080,
                    short: 0,
                }),
                stockLine({
                    material_id: 2,
                    name: 'Нікелева стрічка 0,15×8 мм',
                    unit: 'м',
                    needed: 0.7,
                    in_stock: 940,
                    reserved: 63,
                    short: 0,
                }),
            ],
        }),
    },
    scrap: {
        why: null,
        data: {
            days: 30,
            defects: 6,
            total: 1926,
            share: 0.3,
            reasons: [
                { reason: 'Погана пайка', count: 4 },
                { reason: null, count: 2 },
            ],
        },
    },
});

interface Case {
    name: string;
    at?: string;
    orders?: Order[];
    drafts?: typeof DRAFTS;
    battery?: ReturnType<typeof batteryInsight>;
    act?: (page: Page) => Promise<void>;
    /** A modal or a long page: the window only, or the whole of it. */
    window?: boolean;
}

const list = (name: RegExp) => async (page: Page) => {
    await page
        .getByRole('group', { name: 'Список замовлень' })
        .getByRole('button', { name })
        .click();
};
const openOrder = async (page: Page) => {
    await page.getByRole('button', { name: /№\s4/ }).first().click();
    await page.getByRole('button', { name: 'Відкрити замовлення', exact: true }).click();
    await page
        .getByRole('button', { name: /Назад|До списку/ })
        .first()
        .waitFor();
};

const CASES: Case[] = [
    { name: '01-board' },
    { name: '01-board-full-route', orders: [...ORDERS, FULL] },
    {
        name: '01-board-by-article',
        act: (page) => page.getByRole('button', { name: 'за артикулом' }).click(),
    },
    {
        name: '08b-row-open',
        act: (page) => page.getByRole('button', { name: /№\s4/ }).first().click(),
    },
    {
        name: '08-trend',
        act: (page) => page.getByRole('button', { name: /Порівняння на ту саму/ }).click(),
    },
    { name: '03-drafts', act: list(/Чернетки/) },
    { name: '03b-drafts-empty', drafts: [], act: list(/Чернетки/) },
    {
        name: '03c-form',
        act: (page) => page.getByRole('button', { name: 'Нове замовлення' }).first().click(),
    },
    { name: '04-order-page', act: openOrder },
    {
        name: '04-close',
        window: true,
        act: async (page) => {
            await openOrder(page);
            await page.getByRole('button', { name: 'Закрити замовлення' }).first().click();
        },
    },
    {
        name: '04b-cancel',
        window: true,
        act: async (page) => {
            await openOrder(page);
            await page.getByRole('button', { name: 'Скасувати замовлення' }).first().click();
        },
    },
    { name: '05-shipped', act: list(/Відвантажено/) },
    { name: '05b-cancelled', act: list(/Скасовано/) },
    { name: '05c-archive', act: list(/Архів/) },
    { name: '06-shipments', at: '/panel/production/shipments' },
    {
        name: '07-edit-shipment',
        at: '/panel/production/shipments',
        window: true,
        act: async (page) => {
            await page
                .getByRole('button', { name: /^Змінити/ })
                .first()
                .click();
            const dialog = page.getByRole('dialog');
            await dialog.getByRole('textbox').first().waitFor();
        },
    },
    { name: '09-battery', at: '/panel/production/orders?battery=7' },
    { name: '09-battery-stock', at: '/panel/production/orders?battery=7', battery: FULL_STOCK },
];

async function answer(page: Page, one: Case): Promise<void> {
    const orders = one.orders ?? ORDERS;
    const lists: Record<string, Order[]> = {
        placed: orders,
        shipped: SHIPPED,
        cancelled: CANCELLED,
        archived: ARCHIVED,
    };
    await page.clock.setFixedTime(new Date(NOW));
    await page.route(
        (url) => url.pathname.startsWith('/api/'),
        async (route) => {
            const url = new URL(route.request().url());
            const json = (body: unknown) => route.fulfill({ status: 200, json: body });
            switch (url.pathname) {
                case '/api/v1/foreman/check-session':
                    return json(SESSION);
                case '/api/v1/auth/check':
                    return json({ status: 'error', detail: 'no QR session' });
                case '/api/v1/auth/role-notice':
                    return json({ notice: null });
                case '/api/v1/changes':
                    return json(changes());
                case '/api/v1/orders':
                    return json(envelope(lists[url.searchParams.get('status') ?? 'placed'] ?? []));
                case '/api/v1/orders/counts':
                    return json(
                        envelope({ placed: 5, shipped: 2, cancelled: 2, archived: 1, drafts: 2 }),
                    );
                case '/api/v1/orders/4':
                    return json(envelope(DETAIL));
                case '/api/v1/orders/articles':
                    return json(
                        envelope(
                            CARDS.map(({ id, name, bg }) =>
                                orderArticle({ id, name, color: { bg, fg: '#ffffff' } }),
                            ),
                        ),
                    );
                case '/api/v1/orders/customers':
                    return json(envelope(['ВІМСАП']));
                case '/api/v1/order-drafts':
                    return json(envelope(one.drafts ?? DRAFTS));
                case '/api/v1/shipments':
                    return json(envelope(REGISTER));
                case '/api/v1/order-insight/trend':
                    return json(
                        envelope(
                            trendOf(
                                (url.searchParams.get('period') ?? 'day') as TrendPeriod,
                                orders,
                            ),
                        ),
                    );
                case '/api/v1/order-insight/battery/7':
                    return json(envelope(one.battery ?? batteryInsight()));
                default:
                    return json(envelope([]));
            }
        },
    );
    await page.routeWebSocket(
        (url) => url.pathname === '/ws' || url.pathname.startsWith('/ws/'),
        () => undefined,
    );
}

const SIZES = [
    { width: 1440, height: 900 },
    { width: 1280, height: 800 },
    { width: 768, height: 1024 },
    { width: 375, height: 812 },
];

for (const one of CASES) {
    for (const size of SIZES) {
        test(`${one.name} at ${size.width}`, async ({ browser, baseURL }) => {
            const context = await browser.newContext({
                baseURL: must(baseURL),
                viewport: size,
                locale: 'uk-UA',
                timezoneId: 'Europe/Kyiv',
                colorScheme: 'dark',
                serviceWorkers: 'block',
            });
            const page = await context.newPage();
            const name = `${one.name}-${size.width}`;
            page.on('pageerror', (error) =>
                appendFileSync(path.join(OUT, 'errors.txt'), `${name}: ${error.message}\n`),
            );
            await page.addInitScript(() => {
                window.localStorage.setItem('prometheya-theme', 'dark');
            });
            await answer(page, one);
            await page.goto(one.at ?? '/panel/production/orders', { waitUntil: 'networkidle' });
            await one.act?.(page);
            await page.waitForLoadState('networkidle');
            // Entries and toasts settle before the picture.
            await page.waitForTimeout(500);
            await page.screenshot({
                path: path.join(OUT, `${name}.png`),
                fullPage: !one.window,
                animations: 'disabled',
            });
            const wide = await page.evaluate(() => {
                const doc = document.documentElement;
                const edge = doc.clientWidth;
                const past = Array.from(document.querySelectorAll<HTMLElement>('main *'))
                    .filter((el) => {
                        const box = el.getBoundingClientRect();
                        return box.width > 0 && box.right > edge + 1;
                    })
                    .map((el) => `${el.tagName} «${(el.textContent ?? '').trim().slice(0, 40)}»`);
                return { by: doc.scrollWidth - edge, past: past.slice(0, 4) };
            });
            if (wide.by > 0 || wide.past.length > 0)
                appendFileSync(path.join(OUT, 'wide.txt'), `${name}: ${JSON.stringify(wide)}\n`);
            await context.close();
            expect(wide.by, 'the page scrolls sideways').toBeLessThanOrEqual(0);
        });
    }
}
