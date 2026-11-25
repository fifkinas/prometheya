import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test, type Browser, type Page } from '@playwright/test';

import { changes } from '../src/features/panel-overview/overviewFixtures.ts';
import { orderArticle, orderDetail, orderItem, stockLine } from '../src/test/orders.ts';

/**
 * «У-9a»: the new order form (P-167, layout A) at the widths the owner's
 * pictures were drawn for — a phone at 375, the office tablet at 1024×768 and
 * the director's desktop at 1440×900 — empty, the list of matches with the
 * answer still computing, a clean answer, a short shelf, a term the plant
 * cannot make and the same after its offered term, no term, cards without
 * components («unknown», the plant today), the two refusals and the edit page.
 *
 * Run by `npm run e2e:fit` (e2e/fit.config.ts): no backend. Every `/api/`
 * request is answered here; `POST /orders/check` answers by the case.
 *
 * Each case asserts that the page does not scroll sideways and that no text
 * box of the form spills out of its column, writes the numbers into
 * `fit.txt` and saves a screenshot. `U9A_FIT_DIR` says where; without it they
 * land in e2e/.output/order-form (git-ignored). `U9A_STEP0=1` runs only the
 * «before» case — the form before «У-9a» at 375 with a short shelf — against
 * a tree that still has it.
 */

// Playwright's `locale` does not reach the browser's own date field; the
// browser's UI language does, so the field reads «дд.мм.рррр».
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
            sentence: 'Не вистачає: Комірка EVE 50E — 16 200 шт, Балансувальний провід — 400 шт',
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
            sentence: `Для ${missing.join(', ')} не заповнено комплектуючі (Батареї → картка → Комплектуючі) — перевірку не виконано`,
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
    opts: { coarse?: boolean; theme?: 'light' | 'dark'; refuse?: boolean; edit?: boolean } = {},
): Promise<Page> {
    const context = await browser.newContext({
        viewport: size,
        hasTouch: Boolean(opts.coarse),
        colorScheme: opts.theme ?? 'dark',
        locale: 'uk-UA',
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
    await page.clock.setFixedTime(new Date('2026-11-25T12:40:00+02:00'));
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
                    if (request.method() === 'POST' && opts.refuse)
                        return route.fulfill({ status: 422, json: TERM_REFUSAL });
                    return json(envelope([EDITED]));
                case '/api/v1/orders/12':
                    return json(envelope(EDITED));
                case '/api/v1/orders/articles':
                    return json(envelope(ARTICLES));
                case '/api/v1/orders/customers':
                    return json(envelope(['ТОВ «Дніпро-Енерго»', 'ФОП Савчук']));
                case '/api/v1/orders/check': {
                    // Held: the answer is still being computed, «Очікуйте — рахуємо…».
                    if (kind === 'hold') return undefined;
                    const body = (request.postDataJSON() ?? {}) as { due_date?: string | null };
                    return json(envelope(check(kind, body.due_date ?? null)));
                }
                default:
                    return json(envelope([]));
            }
        },
    );
    await page.routeWebSocket(
        (url) => url.pathname === '/ws' || url.pathname.startsWith('/ws/'),
        () => undefined,
    );
    await page.goto('/panel/production/orders', { waitUntil: 'networkidle' });
    if (opts.edit) {
        await page.getByRole('button', { name: /№ 12/ }).first().click();
        await page.getByRole('button', { name: 'Виправити' }).click();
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
    writeFileSync(FIT, `# order-form fit — ${new Date().toISOString()}\n\n`, { flag: 'a' });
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
}

async function setTerm(page: Page, iso: string) {
    await page.getByLabel('Термін').fill(iso);
    await page.getByLabel('Термін').blur();
}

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
        `press «${press.text}» at ${press.top}–${press.bottom}px, viewport ${press.vh}px, ${
            press.bottom <= press.vh && press.top >= 0 ? 'inside' : 'OUTSIDE'
        } the first screen; card ${press.sticky}, top ${press.cardTop}px`,
        `shelf sentence «${press.sentence}» ends at ${press.sentenceBottom}px — ${
            covered ? 'COVERED by the press card' : 'clear of the press card'
        }`,
        press.warning
            ? `term warning at the press «${press.warning.text}» at ${press.warning.top}–${press.warning.bottom}px, ${
                  press.warning.top >= 0 && press.warning.bottom <= press.vh ? 'inside' : 'OUTSIDE'
              } the first screen`
            : 'term warning at the press: none',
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
                await expect(page.getByText('Перед ним у черзі: № 38, № 40')).toBeVisible();
                if (kind === 'late')
                    await expect(
                        page.getByText(/Найближчий термін без запізнень — 10\.12/).first(),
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
            await expect(page.getByText(/^Очікуйте — рахуємо/)).toBeVisible({ timeout: 5000 });
            const names = await options.evaluateAll((els) =>
                els.map((el) => (el.textContent ?? '').trim().slice(0, 60)),
            );
            const m = await overflowOf(page);
            expect(m.page).toBeLessThanOrEqual(0);
            record(`search-${width.name}`, [
                `page sideways overflow: ${m.page}px`,
                `spills: ${m.spills.join(' | ') || 'none'}`,
                `smallest text: ${m.smallest.size}px «${m.smallest.text}»`,
                `matches of «3s»: ${names.join(' | ')}`,
                'answer: «Очікуйте — рахуємо комплектуючі й перевіряємо склад…» (check held)',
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
        await setTerm(page, TERM);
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
        await shoot(page, 'refusal-term-1440x900', [`the refusal stands at «${at}»`]);
    });

    test('edit at 1440x900', async ({ browser }) => {
        const page = await openForm(browser, DESK.size, 'clean', { edit: true });
        await expect(page.getByRole('heading', { name: /Виправити замовлення/ })).toBeVisible();
        await expect(page.getByText(/уже виготовлено 120 — менше вказати не можна/)).toBeVisible();
        await expect(page.getByText('Перед ним у черзі: № 38, № 40')).toBeVisible();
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
});
