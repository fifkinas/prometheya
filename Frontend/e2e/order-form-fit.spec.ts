import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { chromium, expect, test, type Browser, type Page } from '@playwright/test';

import type { TrendPeriod } from '../src/api/orderInsight.api.ts';
import { changes } from '../src/features/panel-overview/overviewFixtures.ts';
import { trend } from '../src/test/orderTrend.ts';
import { orderArticle, orderDetail, orderItem, stockLine } from '../src/test/orders.ts';

/**
 * «У-9a»: the new order form (P-167, layout A) at the widths the owner's
 * pictures were drawn for — a phone at 375, the office tablet at 1024×768 and
 * the director's desktop at 1440×900 — empty, the list of matches with the
 * answer still computing, a clean answer, a short shelf, a term the plant
 * cannot make and the same after its offered term, no term, cards without
 * components («unknown», the plant today), the two refusals and the edit page.
 * Wave 2 adds a draft opened again (A7; since «ЗВ-8» from «Чернетки», kept on
 * the server), the files with a note (A8), the order page's
 * «Повторити замовлення» (A10), «Термін» empty, filled and unreadable, and
 * the field in a browser that is not Ukrainian (`termin-en`).
 *
 * Run by `npm run e2e:fit` (e2e/fit.config.ts): no backend. Every `/api/`
 * request is answered here, the orders board's counts and trend too;
 * `POST /orders/check` answers by the case.
 *
 * Each case asserts that the page does not scroll sideways and that no text
 * box of the form spills out of its column, writes the numbers into
 * `fit.txt` and saves a screenshot. `U9A_FIT_DIR` says where; without it they
 * land in e2e/.output/order-form (git-ignored). `U9A_STEP0=1` runs only the
 * «before» case — the form before «У-9a» at 375 with a short shelf — against
 * a tree that still has it.
 */

// Playwright's `locale` does not reach a browser's own date field; the
// browser's UI language does. «Термін» is a text `DateField` since wave 2, so
// the flag is kept for the rest of the page and `termin-en` runs without it.
test.use({ launchOptions: { args: ['--lang=uk-UA'] } });

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = process.env.U9A_FIT_DIR?.trim() || path.join(HERE, '.output', 'order-form');
const STEP0 = process.env.U9A_STEP0 === '1';
mkdirSync(OUT, { recursive: true });
const FIT = path.join(OUT, 'fit.txt');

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
    permissions: ['manage_orders', 'approve_orders', 'access_control_panel', 'view_production'],
    landing: 'control_panel',
    print_for: 'trade',
    sections: null,
    may_end_trial: true,
    asked_about_trials: false,
    is_external: false,
};

// Each card carries its colour mark, as the plant's cards do: a hollow dot on
// every row would read as a status nobody explains.
const ARTICLES = [
    orderArticle({ color: { bg: '#1d4ed8', fg: '#ffffff' } }),
    orderArticle({
        id: 8,
        name: 'PRO-4S2P-18650-LG35',
        display_name: '4S2P LG 35',
        cell_code: 'LG35',
        manufacturer: 'LG',
        color: { bg: '#15803d', fg: '#ffffff' },
    }),
    orderArticle({
        id: 9,
        name: 'PRO-6S3P-21700-MOLICEL-P45B',
        display_name: '6S3P Molicel P45B',
        cell_code: 'P45B',
        manufacturer: 'Molicel',
        color: { bg: '#b45309', fg: '#ffffff' },
    }),
    // Two more «3S» cards so the list of matches has the shape of picture A2.
    orderArticle({
        id: 10,
        name: 'PRO-3S6P-21700-50S-01',
        display_name: '3S6P Samsung 50S',
        cell_code: '50S',
        manufacturer: 'Samsung',
        color: { bg: '#7e22ce', fg: '#ffffff' },
    }),
    orderArticle({
        id: 11,
        name: 'PRO-13S4P-21700-EVE50E-01',
        display_name: '13S4P EVE 50E',
        cell_code: 'EVE50E',
        manufacturer: 'EVE',
        color: { bg: '#be123c', fg: '#ffffff' },
    }),
];

/** How `POST /orders/check` answers in a case; `hold` never answers. */
type Answer = 'clean' | 'short' | 'late' | 'unknown' | 'hold';

const STAGES = { assembled: null, welded: null, soldered: null, testing: null };

/** The plant finishes the draft on 10.12; soldering is the slowest stage. */
const AT = '2026-12-10';
/** The term the clean and short cases set (pictures A3 / A4). */
const TERM = '2026-12-12';
/** The term the late case sets: the plant cannot make it, and № 40 slips. */
const LATE_TERM = '2026-12-05';
/** A term already gone by on 25.11: the server refuses it at «Термін». */
const PAST_TERM = '2026-11-20';
/** The panel's clock in every case. */
const NOW = '2026-11-25T12:40:00+02:00';

function eta(clean: string | null) {
    return {
        state: 'estimate',
        days: 9,
        hours: 4,
        at: AT,
        bottleneck: 'soldered',
        stages: [],
        articles: [{ battery_id: 7, stages: STAGES }],
        ahead: [38, 40],
        ...(clean === null ? {} : { clean_due: clean }),
    };
}

const SHORT_LINES = [
    stockLine({
        material_id: 1,
        name: 'Комірка EVE 50E',
        needed: 32400,
        in_stock: 21000,
        reserved: 4800,
        short: 16200,
    }),
    stockLine({
        material_id: 2,
        name: 'Нікелева стрічка 0,15×8 мм',
        unit: 'м',
        needed: 1890,
        in_stock: 2400,
        reserved: 300,
    }),
    stockLine({
        material_id: 3,
        name: 'Балансувальний провід',
        needed: 5400,
        in_stock: 5000,
        reserved: 0,
        short: 400,
    }),
    stockLine({
        material_id: 4,
        name: 'Термоусадка 75 мм прозора',
        unit: 'м',
        needed: 405,
        in_stock: 900,
        reserved: 120,
    }),
    stockLine({
        material_id: 5,
        name: 'Плата BMS 3S 40A',
        needed: 2700,
        in_stock: 3100,
        reserved: 600,
    }),
];

/** As the server answers: a term before 10.12 gets the clean one; № 40 slips only behind such a term. */
function check(kind: Exclude<Answer, 'hold'>, due: string | null) {
    const early = due !== null && due < AT;
    const queue = {
        ahead: [38, 40],
        late: kind === 'late' && early ? [{ id: 40, at: AT, due_date: '2026-12-09' }] : [],
    };
    if (kind === 'short') {
        return {
            status: 'short',
            lines: SHORT_LINES,
            missing: [],
            short_words: 'Комірка EVE 50E, Балансувальний провід',
            sentence: 'Не вистачає: Комірка EVE 50E - 16 200 шт, Балансувальний провід - 400 шт',
            eta: eta(early ? AT : null),
            queue,
        };
    }
    if (kind === 'unknown') {
        // `order_stock.sentence()` for three cards without components — the plant today.
        const missing = ARTICLES.slice(0, 3).map((article) => article.name);
        return {
            status: 'unknown',
            lines: [],
            missing,
            short_words: '',
            sentence: `Для ${missing.join(', ')} не заповнено комплектуючі (Батареї → картка → Комплектуючі) - перевірку не виконано`,
            eta: eta(early ? AT : null),
            queue,
        };
    }
    return {
        status: 'ok',
        lines: SHORT_LINES.map((line) => ({ ...line, short: 0, in_stock: line.needed * 2 })),
        missing: [],
        short_words: '',
        sentence: 'Складу вистачає',
        eta: eta(early ? AT : null),
        queue,
    };
}

/** The order the edit page corrects: 120 of the first line already made. */
const EDITED = orderDetail({
    due_date: TERM,
    items: [
        orderItem({ quantity: 2700, made: 120 }),
        orderItem({
            battery_id: 8,
            article: 'PRO-4S2P-18650-LG35',
            display_name: '4S2P LG 35',
            quantity: 600,
        }),
    ],
    total: 3300,
    made: 120,
});

/** The body `domain_error_handler` sends for a term refused at «Термін». */
const TERM_REFUSAL = { detail: 'Термін не може бути в минулому', where: { field: 'due_date' } };

async function openForm(
    browser: Browser,
    size: { width: number; height: number },
    kind: Answer,
    opts: {
        coarse?: boolean;
        theme?: 'light' | 'dark';
        refuse?: boolean;
        edit?: boolean;
        /** Open the order page of № 12 instead of a form. */
        order?: boolean;
        /**
         * «ЗВ-8»: the server keeps this draft of the signed-in card, and the form
         * is opened from «Чернетки» by «Продовжити».
         */
        draft?: ReturnType<typeof keptDraft>;
        /** A store that refuses the draft (blocked site data). */
        blockStore?: boolean;
        locale?: string;
    } = {},
): Promise<Page> {
    const context = await browser.newContext({
        viewport: size,
        hasTouch: Boolean(opts.coarse),
        colorScheme: opts.theme ?? 'dark',
        locale: opts.locale ?? 'uk-UA',
        timezoneId: 'Europe/Kyiv',
        serviceWorkers: 'block',
    });
    const page = await context.newPage();
    page.on('pageerror', (error) =>
        appendFileSync(path.join(OUT, 'errors.txt'), `${error.message}\n${error.stack ?? ''}\n`),
    );
    page.on('console', (message) => {
        if (message.type() === 'error')
            appendFileSync(path.join(OUT, 'errors.txt'), `console: ${message.text()}\n`);
    });
    if (opts.coarse) {
        const cdp = await context.newCDPSession(page);
        await cdp.send('Emulation.setEmulatedMedia', {
            features: [
                { name: 'pointer', value: 'coarse' },
                { name: 'any-pointer', value: 'coarse' },
                { name: 'hover', value: 'none' },
            ],
        });
    }
    await page.clock.setFixedTime(new Date(NOW));
    const kept = opts.draft;
    if (opts.blockStore)
        await page.addInitScript(() => {
            const proto = Storage.prototype;
            const write = Object.getOwnPropertyDescriptor(proto, 'setItem')?.value as (
                this: Storage,
                key: string,
                value: string,
            ) => void;
            proto.setItem = function (this: Storage, key: string, value: string) {
                if (key.startsWith('orders:draft'))
                    throw new DOMException('blocked', 'SecurityError');
                write.call(this, key, value);
            };
        });
    await page.addInitScript((theme) => {
        try {
            window.localStorage.setItem('prometheya-theme', theme);
        } catch {
            /* a blocked store draws the default */
        }
    }, opts.theme ?? 'dark');
    await page.route(
        (url) => url.pathname.startsWith('/api/'),
        async (route) => {
            const request = route.request();
            const url = new URL(request.url());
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
                    if (request.method() === 'POST') {
                        // The server refuses a term gone by; the case types one (PAST_TERM).
                        const body = (request.postDataJSON() ?? {}) as { due_date?: string | null };
                        if (opts.refuse && body.due_date && body.due_date < NOW.slice(0, 10))
                            return route.fulfill({ status: 422, json: TERM_REFUSAL });
                        return json(envelope(EDITED));
                    }
                    // The board «В роботі» holds № 12; the closed lists are empty.
                    return json(
                        envelope(url.searchParams.get('status') === 'placed' ? [EDITED] : []),
                    );
                case '/api/v1/orders/counts':
                    return json(
                        envelope({
                            placed: 1,
                            shipped: 0,
                            cancelled: 0,
                            archived: 0,
                            drafts: kept ? 1 : 0,
                        }),
                    );
                case '/api/v1/order-drafts':
                    return json(envelope(kept ? [draftRow(kept)] : []));
                case '/api/v1/orders/12':
                    return json(envelope(EDITED));
                case '/api/v1/order-insight/trend':
                    // «ЗВ-13»: the board reads the day's trend beside its rows.
                    return json(
                        envelope(
                            trend({
                                period: (url.searchParams.get('period') ?? 'day') as TrendPeriod,
                            }),
                        ),
                    );
                case '/api/v1/orders/articles':
                    return json(envelope(ARTICLES));
                case '/api/v1/orders/customers':
                    return json(envelope(['ТОВ «Дніпро-Енерго»', 'ФОП Савчук']));
                case '/api/v1/orders/check': {
                    // Held: the answer is still being computed, «Очікуйте - рахуємо…».
                    if (kind === 'hold') return undefined;
                    const body = (request.postDataJSON() ?? {}) as { due_date?: string | null };
                    return json(envelope(check(kind, body.due_date ?? null)));
                }
                default: {
                    // «ЗВ-8»: the form saves itself to the server as a draft,
                    // under its own token, and opens one by that token.
                    const draftPath = url.pathname.startsWith('/api/v1/order-drafts/');
                    const token = decodeURIComponent(url.pathname.split('/').pop() ?? '');
                    if (draftPath && request.method() === 'PUT')
                        return json(envelope({ token, updated_at: NOW }));
                    if (draftPath && request.method() === 'GET' && kept?.token === token)
                        return json(envelope(kept));
                    return json(envelope([]));
                }
            }
        },
    );
    await page.routeWebSocket(
        (url) => url.pathname === '/ws' || url.pathname.startsWith('/ws/'),
        () => undefined,
    );
    await page.goto('/panel/production/orders', { waitUntil: 'networkidle' });
    if (opts.edit || opts.order) {
        // «ЗВ-2»: an order in work is a row of the board «В роботі»; the row
        // opens in place, and «Відкрити замовлення» under it leads to the page.
        await page.getByRole('button', { name: /№\s12/ }).first().click();
        await page.getByRole('button', { name: 'Відкрити замовлення', exact: true }).click();
        if (opts.edit) await page.getByRole('button', { name: 'Виправити' }).click();
    } else if (kept) {
        await page
            .getByRole('group', { name: 'Список замовлень' })
            .getByRole('button', { name: /^Чернетки/ })
            .click();
        await page.getByRole('button', { name: `Продовжити: ${kept.customer}` }).click();
    } else {
        await page.getByRole('button', { name: 'Нове замовлення' }).first().click();
    }
    return page;
}

async function overflowOf(page: Page) {
    return page.evaluate(() => {
        const doc = document.documentElement;
        const spills: string[] = [];
        // The form's own root: the page title's block and everything after it.
        const title = Array.from(document.querySelectorAll('h2')).find((h) =>
            /замовлення/i.test(h.textContent ?? ''),
        );
        const form = title?.parentElement?.parentElement ?? document.body;
        // A box whose own content is wider than it is — a table or a word
        // that pushes past its column.
        for (const el of Array.from(form.querySelectorAll<HTMLElement>('*'))) {
            // A sticky bar that bleeds to the screen's edge (`-mx-4`) widens its
            // parents on purpose; it is not a spill.
            if (el.querySelector(':scope > .sticky')) continue;
            if (
                el.scrollWidth - el.clientWidth > 1 &&
                getComputedStyle(el).overflowX === 'visible'
            ) {
                const text = (el.textContent ?? '').trim().slice(0, 40);
                if (el.clientWidth > 0)
                    spills.push(
                        `${el.tagName.toLowerCase()} +${el.scrollWidth - el.clientWidth}px «${text}»`,
                    );
            }
        }
        const smallest = Array.from(form.querySelectorAll<HTMLElement>('*'))
            .filter(
                (el) =>
                    el.childNodes.length > 0 &&
                    Array.from(el.childNodes).some(
                        (n) => n.nodeType === 3 && (n.textContent ?? '').trim(),
                    ),
            )
            .map((el) => ({
                size: parseFloat(getComputedStyle(el).fontSize),
                text: (el.textContent ?? '').trim().slice(0, 30),
            }))
            .reduce((a, b) => (b.size < a.size ? b : a), { size: 99, text: '' });
        return { page: doc.scrollWidth - doc.clientWidth, spills: spills.slice(0, 8), smallest };
    });
}

function record(name: string, lines: string[]): void {
    appendFileSync(FIT, [`## ${name}`, ...lines, ''].join('\n'));
}

test.beforeAll(() => {
    writeFileSync(FIT, `# order-form fit - ${new Date().toISOString()}\n\n`, { flag: 'a' });
});

test.describe('before: the form as it was, 375 with a short shelf', () => {
    test.skip(!STEP0, 'U9A_STEP0=1 only');

    test('old form at 375', async ({ browser }) => {
        const page = await openForm(browser, { width: 375, height: 812 }, 'short', {
            coarse: true,
        });
        await page.getByLabel('Пошук виробу').fill('3S4P');
        await page
            .getByRole('button', { name: /PRO-3S4P/ })
            .first()
            .click();
        await page.getByLabel('Кількість, шт').first().fill('2700');
        await page.getByLabel('Кількість, шт').first().blur();
        // The form before «У-9a» checked the shelf on a press.
        await page.getByRole('button', { name: 'Перевірити склад' }).click();
        const shelf = page.getByRole('region', { name: 'Склад' });
        await expect(shelf.getByRole('table')).toBeVisible();
        await shelf.scrollIntoViewIfNeeded();
        const m = await overflowOf(page);
        const table = await shelf.getByRole('table').evaluate((el) => {
            const box = el.parentElement ?? el;
            return {
                table: el.scrollWidth,
                box: box.clientWidth,
                boxScroll: getComputedStyle(box).overflowX,
            };
        });
        record('step0-old-form-375-short', [
            `page sideways overflow: ${m.page}px`,
            `stock table ${table.table}px in a ${table.box}px box (overflow-x ${table.boxScroll})`,
            `spills: ${m.spills.join(' | ') || 'none'}`,
        ]);
        await page.screenshot({
            path: path.join(OUT, 'step0-old-form-375-short.png'),
            fullPage: true,
        });
    });
});

const WIDTHS = [
    { name: '375', size: { width: 375, height: 812 }, coarse: true },
    { name: '1024x768', size: { width: 1024, height: 768 }, coarse: false },
    { name: '1440x900', size: { width: 1440, height: 900 }, coarse: false },
];
const PHONE = WIDTHS[0] ?? { name: '375', size: { width: 375, height: 812 }, coarse: true };
const DESK = WIDTHS[2] ?? { name: '1440x900', size: { width: 1440, height: 900 }, coarse: false };

async function addLine(page: Page, text: string, qty: string) {
    const search = page.getByRole('combobox', { name: 'Пошук виробу' });
    await search.click();
    await search.fill(text);
    await search.press('Enter');
    const quantity = page.getByRole('textbox', { name: /^Кількість, шт/ }).last();
    await expect(quantity).toBeFocused();
    await quantity.fill(qty);
    await quantity.press('Enter');
    // Enter hands focus back to «Пошук виробу» on a zero-delay timer; whatever
    // the spec types next would otherwise land in the search box.
    await expect(search).toBeFocused();
}

/** «Термін» is typed as «дд.мм.рррр» (a `DateField`) and read on leaving it. */
const typed = (iso: string) => iso.split('-').reverse().join('.');

async function setTerm(page: Page, iso: string) {
    await page.getByLabel('Термін').fill(typed(iso));
    await page.getByLabel('Термін').blur();
}

/** A draft as the form writes it, kept at 12:05 on the panel's day. */
function keptDraft(extra: object = {}) {
    const line = (article: (typeof ARTICLES)[number], quantity: string) => ({
        battery_id: article.id,
        article: article.name,
        display_name: article.display_name,
        color: article.color,
        media: null,
        quantity,
        made: 0,
    });
    const [first, second] = ARTICLES;
    return {
        customer: 'ТОВ «Дніпро-Енерго»',
        external_number: 'ДЕ-2211',
        due: TERM,
        note: '',
        lines: [
            ...(first ? [line(first, '2\u00a0700')] : []),
            ...(second ? [line(second, '600')] : []),
            // A card the plant has since retired: skipped and named on restore.
            {
                battery_id: 99,
                article: 'PRO-2S1P-18650-OLD',
                display_name: null,
                color: null,
                media: null,
                quantity: '50',
                made: 0,
            },
        ],
        token: 'b3f1c7e2-4a5d-4e8f-9c0b-1d2e3f405162',
        files: 1,
        saved_at: '2026-11-25T12:05:00+02:00',
        ...extra,
    };
}

/** The row «Чернетки» lists for a kept draft, as `services/order_drafts.py` answers it. */
function draftRow(draft: ReturnType<typeof keptDraft>) {
    return {
        token: draft.token,
        updated_at: draft.saved_at,
        customer: draft.customer,
        items: draft.lines.map((line) => `${line.article} × ${line.quantity}`).join(', '),
        total: draft.lines.reduce((sum, line) => sum + Number(line.quantity.replace(/\D/g, '')), 0),
        due: draft.due,
    };
}

/** The «Кому і коли» card that holds «Термін», for the field's own shots. */
const termCard = (page: Page) => page.getByLabel('Термін').locator('xpath=ancestor::section[1]');

/**
 * Where the press stands with the page at its top, and whether its card
 * covers the shelf sentence — the first line of «Завод відповідає».
 */
async function pressOf(page: Page) {
    await page.evaluate(() => window.scrollTo(0, 0));
    return page.evaluate(() => {
        const button = Array.from(document.querySelectorAll('button')).find((b) =>
            /^(Розмістити|Зберегти зміни)/.test((b.textContent ?? '').trim()),
        );
        const card = button?.closest('section');
        const answer = document.getElementById('order-form-plant')?.closest('section');
        const sentence = answer?.querySelector('h3 + * p, h3 + p, h3 ~ div p');
        const r = button?.getBoundingClientRect();
        const c = card?.getBoundingClientRect();
        // The words themselves, not the tone box around them.
        const words = document.createRange();
        if (sentence) words.selectNodeContents(sentence);
        const s = sentence ? words.getBoundingClientRect() : undefined;
        return {
            text: (button?.textContent ?? '').trim(),
            top: Math.round(r?.top ?? -1),
            bottom: Math.round(r?.bottom ?? -1),
            vh: window.innerHeight,
            cardTop: Math.round(c?.top ?? -1),
            sentence: (sentence?.textContent ?? '').trim().slice(0, 40),
            sentenceBottom: Math.round(s?.bottom ?? -1),
            sticky: card ? getComputedStyle(card).position : 'none',
            // The term warning the press repeats above itself (card or bar).
            warning: (() => {
                const line = button?.parentElement?.querySelector(':scope > p[role="status"]');
                if (!line) return null;
                const w = line.getBoundingClientRect();
                return {
                    text: (line.textContent ?? '').trim(),
                    top: Math.round(w.top),
                    bottom: Math.round(w.bottom),
                };
            })(),
        };
    });
}

/** Warning-tone boxes on the form (`role=status` carries the warnings). */
async function warningsOf(page: Page): Promise<string[]> {
    return page
        .locator('[role="status"]')
        .evaluateAll((els) => els.map((el) => (el.textContent ?? '').trim().slice(0, 80)));
}

/**
 * Every «·» row on the page (`DotRow`), read line by line from the boxes the
 * browser drew: a group opens a line when it stands lower than the one before
 * it (by more than half its height) or left of it.
 * A separator counts as drawn when it lies inside the row's own box (the row
 * clips the 1em strip to its left). Counted: lines that open with a drawn «·»,
 * lines whose last group is a «·» with nothing after it, and two groups on one
 * line with no drawn «·» between them.
 */
async function dotRowsOf(page: Page) {
    return page.locator('.dot-row').evaluateAll((rows) => {
        let lines = 0;
        let wrapped = 0;
        let opens = 0;
        let ends = 0;
        let missing = 0;
        for (const row of rows) {
            const box = row.getBoundingClientRect();
            if (box.width === 0) continue;
            const groups = Array.from(row.querySelectorAll(':scope > * > .dot-row-group'));
            // Two groups share a line when neither is lower by half a group's height
            // and the second stands to the right of the first.
            const sameLine = (a: DOMRect, b: DOMRect) =>
                Math.abs(b.top - a.top) < Math.min(a.height, b.height) / 2 && b.left > a.left;
            let prev: DOMRect | undefined;
            let rowLines = 0;
            groups.forEach((group, index) => {
                const g = group.getBoundingClientRect();
                const sep = group.firstElementChild?.getBoundingClientRect();
                const body = group.children[1]?.getBoundingClientRect();
                const drawn = sep !== undefined && sep.left >= box.left - 0.5;
                const opensLine = prev === undefined || !sameLine(prev, g);
                if (opensLine) {
                    rowLines += 1;
                    if (drawn) opens += 1;
                } else if (!drawn) missing += 1;
                const next = groups[index + 1]?.getBoundingClientRect();
                const closesLine = next === undefined || !sameLine(g, next);
                if (closesLine && drawn && (body === undefined || body.width === 0)) ends += 1;
                prev = g;
            });
            lines += rowLines;
            if (rowLines > 1) wrapped += 1;
        }
        return { rows: rows.length, lines, wrapped, opens, ends, missing };
    });
}

async function dotLine(page: Page): Promise<string> {
    const d = await dotRowsOf(page);
    expect(d.opens, 'a line opens with «·»').toBe(0);
    expect(d.ends, 'a line ends with «·»').toBe(0);
    expect(d.missing, 'two groups on one line without «·»').toBe(0);
    return `«·» rows: ${String(d.rows)} (${String(d.wrapped)} wrapped, ${String(d.lines)} lines); a line opening with «·»: ${String(d.opens)}; ending with «·»: ${String(d.ends)}; groups on a line without «·»: ${String(d.missing)}`;
}

async function shoot(
    page: Page,
    name: string,
    lines: string[] = [],
    opts: { screen?: boolean; full?: boolean } = {},
) {
    const m = await overflowOf(page);
    expect(m.page).toBeLessThanOrEqual(0);
    const press = await pressOf(page);
    const covered =
        press.sticky === 'sticky' && press.cardTop >= 0 && press.cardTop < press.sentenceBottom;
    record(name, [
        `page sideways overflow: ${m.page}px`,
        `spills: ${m.spills.join(' | ') || 'none'}`,
        `smallest text: ${m.smallest.size}px «${m.smallest.text}»`,
        `press «${press.text}» at ${press.top}-${press.bottom}px, viewport ${press.vh}px, ${
            press.bottom <= press.vh && press.top >= 0 ? 'inside' : 'OUTSIDE'
        } the first screen; card ${press.sticky}, top ${press.cardTop}px`,
        `shelf sentence «${press.sentence}» ends at ${press.sentenceBottom}px - ${
            covered ? 'COVERED by the press card' : 'clear of the press card'
        }`,
        press.warning
            ? `term warning at the press «${press.warning.text}» at ${press.warning.top}-${press.warning.bottom}px, ${
                  press.warning.top >= 0 && press.warning.bottom <= press.vh ? 'inside' : 'OUTSIDE'
              } the first screen`
            : 'term warning at the press: none',
        await dotLine(page),
        ...lines,
    ]);
    if (opts.full !== false)
        await page.screenshot({ path: path.join(OUT, `${name}.png`), fullPage: true });
    if (opts.screen) await page.screenshot({ path: path.join(OUT, `${name}-screen.png`) });
}

test.describe('the new form', () => {
    test.skip(STEP0, 'the «before» run only');

    for (const width of WIDTHS) {
        test(`empty at ${width.name}`, async ({ browser }) => {
            const page = await openForm(browser, width.size, 'clean', { coarse: width.coarse });
            await expect(page.getByRole('heading', { name: 'Нове замовлення' })).toBeVisible();
            await shoot(page, `empty-${width.name}`);
        });

        for (const kind of ['clean', 'short', 'late'] as const) {
            test(`${kind} at ${width.name}`, async ({ browser }) => {
                const page = await openForm(browser, width.size, kind, { coarse: width.coarse });
                await addLine(page, '3s4p', '2700');
                await addLine(page, 'lg35', '600');
                await setTerm(page, kind === 'late' ? LATE_TERM : TERM);
                await expect(page.getByText(/^Перед ним у черзі: №\s38, №\s40/)).toBeVisible();
                if (kind === 'late')
                    await expect(
                        page.getByText(/Найближчий термін без запізнень - 10\.12/).first(),
                    ).toBeVisible();
                else
                    await expect(
                        page.getByRole('button', {
                            name:
                                kind === 'short'
                                    ? /попри нестачу/
                                    : width.coarse
                                      ? /^Розмістити: /
                                      : /до 12\.12$/,
                        }),
                    ).toBeVisible();
                await shoot(page, `${kind}-${width.name}`, [], { screen: true });
            });
        }
    }

    for (const width of [PHONE, DESK]) {
        test(`search at ${width.name}`, async ({ browser }) => {
            const page = await openForm(browser, width.size, 'hold', { coarse: width.coarse });
            await addLine(page, 'PRO-3S6P', '1500');
            const search = page.getByRole('combobox', { name: 'Пошук виробу' });
            await search.click();
            await search.fill('3s');
            const options = page.getByRole('listbox').getByRole('option');
            await expect(options.first()).toHaveAttribute('aria-selected', 'true');
            await expect(page.getByText(/^Очікуйте - рахуємо/)).toBeVisible({ timeout: 5000 });
            const names = await options.evaluateAll((els) =>
                els.map((el) => (el.textContent ?? '').trim().slice(0, 60)),
            );
            // Each row's height and whether its code is cut («…») or whole —
            // under 480 px it wraps instead (wave 2).
            const rows = await options.evaluateAll((els) =>
                els.map((el) => {
                    const code = el.querySelector<HTMLElement>('.truncate');
                    const cut = code ? code.scrollWidth > code.clientWidth + 1 : false;
                    const lines = code
                        ? Math.round(
                              code.getBoundingClientRect().height /
                                  parseFloat(getComputedStyle(code).lineHeight || '20'),
                          )
                        : 0;
                    return `${(code?.textContent ?? '').trim()} ${Math.round(
                        el.getBoundingClientRect().height,
                    )}px, code ${cut ? 'CUT' : 'whole'} on ${String(lines)} line(s)`;
                }),
            );
            const m = await overflowOf(page);
            expect(m.page).toBeLessThanOrEqual(0);
            record(`search-${width.name}`, [
                `page sideways overflow: ${m.page}px`,
                `spills: ${m.spills.join(' | ') || 'none'}`,
                `smallest text: ${m.smallest.size}px «${m.smallest.text}»`,
                `matches of «3s»: ${names.join(' | ')}`,
                `rows: ${rows.join(' | ')}`,
                'answer: «Очікуйте - рахуємо комплектуючі й перевіряємо склад…» (check held)',
            ]);
            await page.screenshot({ path: path.join(OUT, `search-${width.name}.png`) });
        });

        test(`noterm at ${width.name}`, async ({ browser }) => {
            const page = await openForm(browser, width.size, 'clean', { coarse: width.coarse });
            await addLine(page, '3s4p', '2700');
            await addLine(page, 'lg35', '600');
            await expect(
                page.getByText(/Без терміну замовлення стає в кінець черги: ≈ 10\.12/),
            ).toBeVisible();
            const warnings = await warningsOf(page);
            await shoot(page, `noterm-${width.name}`, [
                `warning boxes: ${warnings.length ? warnings.join(' | ') : 'none'}`,
            ]);
        });

        test(`unknown at ${width.name}`, async ({ browser }) => {
            const page = await openForm(browser, width.size, 'unknown', { coarse: width.coarse });
            await addLine(page, '3s4p', '2700');
            await addLine(page, 'lg35', '600');
            await addLine(page, 'p45b', '300');
            await setTerm(page, TERM);
            await expect(page.getByText(/не заповнено комплектуючі/)).toBeVisible();
            const press = page.getByRole('button', { name: /^Розмістити/ });
            // The phone's short label names the pieces only (`pressLabel`).
            await expect(press).toHaveText(width.coarse ? /^Розмістити: / : /до 12\.12$/);
            const looks: string = await press.evaluate(
                (el: Element) => el.getAttribute('class') ?? '',
            );
            const offered = await page.getByRole('button', { name: 'Показати залишки' }).count();
            const sentence = await page.getByText(/не заповнено комплектуючі/).evaluate((el) => {
                const r = el.getBoundingClientRect();
                const box = el.parentElement?.getBoundingClientRect();
                return {
                    w: Math.round(r.width),
                    scroll: el.scrollWidth - el.clientWidth,
                    inside: box ? r.right <= box.right + 0.5 && r.left >= box.left - 0.5 : true,
                };
            });
            await shoot(
                page,
                `unknown-${width.name}`,
                [
                    `press look: ${looks.includes('bg-danger') ? 'DANGER' : looks.includes('bg-success') ? 'green (success)' : looks}`,
                    `«Показати залишки» offered: ${offered ? 'YES' : 'no'}`,
                    `sentence box ${sentence.w}px wide, own overflow ${sentence.scroll}px, ${
                        sentence.inside ? 'inside its column' : 'OUTSIDE its column'
                    }`,
                ],
                { screen: true },
            );
        });
    }

    test('late, the offered term applied, at 1440x900', async ({ browser }) => {
        const page = await openForm(browser, DESK.size, 'late');
        await addLine(page, '3s4p', '2700');
        await addLine(page, 'lg35', '600');
        await setTerm(page, LATE_TERM);
        await page.getByRole('button', { name: 'Поставити термін 10.12' }).first().click();
        await expect(page.getByRole('button', { name: /^Розмістити.*до 10\.12$/ })).toBeVisible();
        await expect(page.getByText(/Завод закінчить це замовлення ≈ 10\.12/)).toBeVisible();
        const term = await page.getByLabel('Термін').inputValue();
        expect(term).toBe('10.12.2026');
        const warnings = await warningsOf(page);
        await shoot(page, 'late-applied-1440x900', [
            `«Термін» holds ${term}`,
            `warning boxes: ${warnings.length ? warnings.join(' | ') : 'none'}`,
        ]);
    });

    test('refusals at 1440x900: an empty quantity, then the term', async ({ browser }) => {
        const page = await openForm(browser, DESK.size, 'clean', { refuse: true });
        await addLine(page, '3s4p', '2700');
        const search = page.getByRole('combobox', { name: 'Пошук виробу' });
        await search.click();
        await search.fill('lg35');
        await search.press('Enter');
        // A term gone by, typed: the server's refusal below is about it.
        await setTerm(page, PAST_TERM);
        await page.getByRole('button', { name: /^Розмістити/ }).click();
        await expect(page.getByText('Не вказано кількість')).toBeVisible();
        await shoot(page, 'refusal-line-1440x900', [
            'one flow cannot hold both: the line is filled before the server is asked',
        ]);

        await page
            .getByRole('textbox', { name: /^Кількість, шт/ })
            .last()
            .fill('600');
        await page.getByRole('button', { name: /^Розмістити/ }).click();
        await expect(page.getByText('Термін не може бути в минулому')).toBeVisible();
        const at = await page
            .getByText('Термін не може бути в минулому')
            .evaluate(
                (el) =>
                    el.closest('div')?.querySelector('label')?.textContent?.trim() ?? 'no label',
            );
        await shoot(page, 'refusal-term-1440x900', [
            `the refusal stands at «${at}»; «Термін» holds ${await page.getByLabel('Термін').inputValue()}`,
        ]);
    });

    test('edit at 1440x900', async ({ browser }) => {
        const page = await openForm(browser, DESK.size, 'clean', { edit: true });
        await expect(page.getByRole('heading', { name: /Виправити замовлення/ })).toBeVisible();
        await expect(page.getByText(/уже виготовлено 120 - менше вказати не можна/)).toBeVisible();
        await expect(page.getByText(/^Перед ним у черзі: №\s38, №\s40/)).toBeVisible();
        const files = await page.getByText(/Що це за файл|Файли/).count();
        await shoot(page, 'edit-1440x900', [
            `«Пояснення до зміни»: ${(await page.getByLabel('Пояснення до зміни').count()) ? 'shown' : 'MISSING'}`,
            `files block: ${files ? 'SHOWN' : 'none'}`,
        ]);
    });

    test('light theme, short, at 1440x900 and 375', async ({ browser }) => {
        for (const width of [DESK, PHONE]) {
            const page = await openForm(browser, width.size, 'short', {
                theme: 'light',
                coarse: width.coarse,
            });
            await addLine(page, '3s4p', '2700');
            await addLine(page, 'lg35', '600');
            await setTerm(page, TERM);
            await expect(page.getByRole('button', { name: /попри нестачу/ })).toBeVisible();
            await shoot(page, `short-${width.name}-light`);
            await page.context().close();
        }
    });

    for (const width of [DESK, PHONE]) {
        test(`draft restored (A7) at ${width.name}`, async ({ browser }) => {
            const page = await openForm(browser, width.size, 'clean', {
                coarse: width.coarse,
                draft: keptDraft(),
            });
            // «ЗВ-8»: the band says only what the draft could not bring; when it
            // was saved stands beside «Нове замовлення» («Чернетку збережено …»).
            const kept = page.getByRole('status').filter({ hasText: /Файли доведеться/ });
            await expect(kept).toContainText('Файли доведеться вибрати знову');
            await expect(kept).toContainText(
                'PRO-2S1P-18650-OLD більше не замовляється - рядок пропущено',
            );
            const saved = page.getByRole('status').filter({ hasText: /^Чернетку збережено/ });
            await expect(saved).toContainText(/^Чернетку збережено о \d\d:\d\d$/);
            // The plant is asked 600 ms after the form opens with lines.
            await expect(page.getByText('Складу вистачає').first()).toBeVisible();
            // The second button stands only in the wide layout.
            const backs = page.getByRole('button', { name: /^До списку/ });
            const back =
                (await backs.count()) > 1 ? await backs.last().textContent() : 'none (narrow)';
            const lines = await page.getByRole('textbox', { name: /^Кількість, шт/ }).count();
            await shoot(
                page,
                `draft-${width.name}`,
                [
                    `restored: ${String(lines)} lines, «Термін» ${await page.getByLabel('Термін').inputValue()}`,
                    `band: «${((await kept.textContent()) ?? '').replace(/\s+/g, ' ').trim()}»`,
                    `saved: «${((await saved.textContent()) ?? '').trim()}»`,
                    `second button: «${(back ?? '').trim()}»`,
                ],
                { screen: true },
            );
        });

        test(`files and note (A8) at ${width.name}`, async ({ browser }) => {
            const page = await openForm(browser, width.size, 'clean', { coarse: width.coarse });
            await addLine(page, '3s4p', '2700');
            await page.getByLabel('Файли до замовлення').setInputFiles([
                {
                    name: 'nakladna-2211.pdf',
                    mimeType: 'application/pdf',
                    buffer: Buffer.from('%PDF-1.4 '.padEnd(182_000, '0')),
                },
                {
                    name: 'specyfikatsiia-dnipro-energo-lystopad.xlsx',
                    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    buffer: Buffer.from(''.padEnd(48_000, '0')),
                },
            ]);
            const note = page.getByLabel('Примітка');
            const rowsBefore = await note.evaluate((el) =>
                Math.round(el.getBoundingClientRect().height),
            );
            await note.fill(
                'Пакування по 10 шт у коробці.\nНаклейки з номером замовлення на кожній коробці.\nВідвантаження двома машинами.',
            );
            const rowsAfter = await note.evaluate((el) =>
                Math.round(el.getBoundingClientRect().height),
            );
            const kinds = await page
                .getByRole('combobox', { name: /^Що це за файл: / })
                .evaluateAll((els) =>
                    els.map((el) => {
                        const box = el as HTMLSelectElement;
                        return `${box.getAttribute('aria-label') ?? ''} = ${box.selectedOptions[0]?.textContent ?? box.value}`;
                    }),
                );
            // On a phone the whole name is read: it wraps, the row grows, and the
            // size, the kind and «Прибрати» stay in view at their touch height.
            const rows = await page
                .getByRole('list')
                .filter({ has: page.getByRole('combobox', { name: /^Що це за файл: / }) })
                .locator('li')
                .evaluateAll((items) =>
                    items.map((li) => {
                        const name = li.firstElementChild as HTMLElement;
                        const style = getComputedStyle(name);
                        const lineHeight = parseFloat(style.lineHeight) || 20;
                        const box = (el: Element | null) => el?.getBoundingClientRect();
                        const select = box(li.querySelector('select'));
                        const remove = box(li.querySelector('button'));
                        const size = box(name.nextElementSibling);
                        const vw = document.documentElement.clientWidth;
                        const inView = (r: DOMRect | undefined) =>
                            r !== undefined && r.left >= 0 && r.right <= vw;
                        return {
                            cut: name.scrollWidth > name.clientWidth + 1,
                            lines: Math.round(name.getBoundingClientRect().height / lineHeight),
                            row: Math.round(li.getBoundingClientRect().height),
                            inView: inView(select) && inView(remove) && inView(size),
                            select: Math.round(select?.height ?? 0),
                            remove: Math.round(remove?.height ?? 0),
                        };
                    }),
                );
            if (width.coarse)
                for (const row of rows) {
                    expect(row.cut, 'a file name cut on a phone').toBe(false);
                    expect(row.inView, 'size, kind or «Прибрати» out of view').toBe(true);
                    expect(row.select).toBeGreaterThanOrEqual(44);
                    expect(row.remove).toBeGreaterThanOrEqual(44);
                }
            await page.getByLabel('Примітка').scrollIntoViewIfNeeded();
            await shoot(page, `files-${width.name}`, [
                `file rows: ${rows
                    .map(
                        (r) =>
                            `name ${r.cut ? 'CUT' : 'whole'} on ${String(r.lines)} line(s), row ${String(r.row)}px, size/kind/«Прибрати» ${r.inView ? 'in view' : 'OUT OF VIEW'}, kind ${String(r.select)}px, «Прибрати» ${String(r.remove)}px`,
                    )
                    .join(' | ')}`,
                `kinds: ${kinds.join(' | ')}`,
                `note ${String(rowsBefore)}px empty → ${String(rowsAfter)}px with three lines`,
            ]);
        });

        test(`repeat (A10) at ${width.name}`, async ({ browser }) => {
            const page = await openForm(browser, width.size, 'clean', {
                coarse: width.coarse,
                order: true,
                draft: keptDraft(),
            });
            const repeat = page.getByRole('button', { name: 'Повторити замовлення' });
            await expect(repeat).toBeVisible();
            await page.screenshot({
                path: path.join(OUT, `repeat-${width.name}.png`),
                fullPage: true,
            });
            record(`repeat-${width.name}`, [await dotLine(page)]);
            await repeat.click();
            // «ЗВ-8»: a person keeps many drafts, each its own row of «Чернетки»,
            // so a repeat no longer asks about the one kept: the form opens at once.
            await expect(page.getByRole('heading', { name: 'Нове замовлення' })).toBeVisible();
            const dialogs = await page.getByRole('dialog').count();
            const asked = await page.getByRole('group', { name: /чернетк/i }).count();
            expect(dialogs, 'a dialog over the repeat').toBe(0);
            await expect(
                page.getByText(/^Без терміну замовлення стає в кінець черги/).first(),
            ).toBeVisible();
            const lines = await page.getByRole('textbox', { name: /^Кількість, шт/ }).count();
            await shoot(page, `repeat-form-${width.name}`, [
                `with a draft kept: dialogs ${String(dialogs)}, a question about the draft: ${asked ? 'SHOWN' : 'none'}`,
                `the new form: ${String(lines)} lines, «Термін» «${await page.getByLabel('Термін').inputValue()}», «Номер замовлення у замовника» «${await page.getByLabel('Номер замовлення у замовника').inputValue()}»`,
            ]);
        });

        test(`«Термін» empty, filled, unreadable at ${width.name}`, async ({ browser }) => {
            const page = await openForm(browser, width.size, 'clean', { coarse: width.coarse });
            await addLine(page, '3s4p', '2700');
            const field = page.getByLabel('Термін');
            await termCard(page).evaluate((el) => el.scrollIntoView({ block: 'center' }));
            await termCard(page).screenshot({
                path: path.join(OUT, `termin-empty-${width.name}.png`),
            });
            await setTerm(page, TERM);
            await termCard(page).screenshot({
                path: path.join(OUT, `termin-filled-${width.name}.png`),
            });
            const filled = await field.inputValue();
            await field.fill('31.02.2026');
            await field.blur();
            await expect(
                page.getByText('Дата - день.місяць.рік, наприклад 12.12.2026'),
            ).toBeVisible();
            let posted = 0;
            page.on('request', (request) => {
                if (
                    request.method() === 'POST' &&
                    new URL(request.url()).pathname === '/api/v1/orders'
                )
                    posted += 1;
            });
            await page.getByRole('button', { name: /^Розмістити/ }).click();
            await expect(field).toBeFocused();
            await termCard(page).evaluate((el) => el.scrollIntoView({ block: 'center' }));
            await termCard(page).screenshot({
                path: path.join(OUT, `termin-error-${width.name}.png`),
            });
            const calendar = await page
                .getByRole('button', { name: 'Обрати дату в календарі' })
                .count();
            record(`termin-${width.name}`, [
                `placeholder «${(await field.getAttribute('placeholder')) ?? ''}», filled reads «${filled}»`,
                `unreadable «31.02.2026»: the sentence under the field; the press placed ${String(posted)} orders and left the focus in «Термін»`,
                `calendar button: ${calendar ? 'shown' : 'none'}`,
            ]);
        });
    }

    test('files and note (A8), light, at 1440x900', async ({ browser }) => {
        const page = await openForm(browser, DESK.size, 'clean', { theme: 'light' });
        await addLine(page, '3s4p', '2700');
        await page.getByLabel('Файли до замовлення').setInputFiles([
            {
                name: 'nakladna-2211.pdf',
                mimeType: 'application/pdf',
                buffer: Buffer.from('%PDF-1.4'),
            },
            { name: 'foto-palety.jpg', mimeType: 'image/jpeg', buffer: Buffer.from('jpg') },
        ]);
        await page
            .getByLabel('Примітка')
            .fill('Пакування по 10 шт у коробці.\nВідвантаження двома машинами.');
        await shoot(page, 'files-1440x900-light');
    });

    test('a store that refuses the draft, at 1440x900', async ({ browser }) => {
        const page = await openForm(browser, DESK.size, 'clean', { blockStore: true });
        await addLine(page, '3s4p', '2700');
        // «ЗВ-8»: the server keeps the draft, so a browser that refuses its own
        // copy loses nothing, and the line beside the title says it was saved.
        const saved = page.getByRole('status').filter({ hasText: /^Чернетку збережено/ });
        await expect(saved).toContainText('Чернетку збережено о 12:40');
        const back = await page
            .getByRole('button', { name: /^До списку/ })
            .last()
            .textContent();
        await shoot(page, 'draft-refused-1440x900', [
            `saved: «${((await saved.textContent()) ?? '').trim()}»`,
            `second button: «${(back ?? '').trim()}»`,
        ]);
    });
});

test.describe('«Термін» in a browser that is not Ukrainian', () => {
    test.skip(STEP0, 'the «before» run only');
    // A browser of its own, launched without `--lang=uk-UA`, and an English
    // context: what an office PC with an English Chrome draws. (`test.use`
    // cannot change the launch flags inside one file's group.)
    test('termin-en at 1440x900', async () => {
        const own = await chromium.launch({ args: [] });
        const page = await openForm(own, DESK.size, 'clean', { locale: 'en-US' });
        await addLine(page, '3s4p', '2700');
        const field = page.getByLabel('Термін');
        const language = await page.evaluate(() => navigator.language);
        const empty = (await field.getAttribute('placeholder')) ?? '';
        await setTerm(page, TERM);
        const value = await field.inputValue();
        record('termin-en-1440x900', [
            `navigator.language ${language}; the field's placeholder «${empty}», typed «${typed(TERM)}», reads «${value}»`,
            `the press: «${((await page.getByRole('button', { name: /^Розмістити/ }).textContent()) ?? '').trim()}»`,
        ]);
        await page.screenshot({ path: path.join(OUT, 'termin-en-1440x900.png') });
        await own.close();
    });
});
