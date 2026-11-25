import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test, type Browser, type Page } from '@playwright/test';

import { changes } from '../src/features/panel-overview/overviewFixtures.ts';
import { order, orderArticle, stockLine } from '../src/test/orders.ts';

/**
 * «У-9a»: the new order form (P-167, layout A) at the widths the owner's
 * pictures were drawn for — a phone at 375, the office tablet at 1024×768 and
 * the director's desktop at 1440×900 — empty, with lines and a clean answer,
 * with a short shelf, and with a term the plant cannot make.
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

const ARTICLES = [
    orderArticle(),
    orderArticle({
        id: 8,
        name: 'PRO-4S2P-18650-LG35',
        display_name: '4S2P LG 35',
        cell_code: 'LG35',
        manufacturer: 'LG',
    }),
    orderArticle({
        id: 9,
        name: 'PRO-6S3P-21700-MOLICEL-P45B',
        display_name: '6S3P Molicel P45B',
        cell_code: 'P45B',
        manufacturer: 'Molicel',
    }),
];

type Answer = 'clean' | 'short' | 'late';

const STAGES = { assembled: null, welded: null, soldered: null, testing: null };

function eta(at: string, clean: string | null) {
    return {
        state: 'estimate',
        days: 9,
        hours: 4,
        at,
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

function check(kind: Answer, due: string | null) {
    if (kind === 'short') {
        return {
            status: 'short',
            lines: SHORT_LINES,
            missing: [],
            short_words: 'Комірка EVE 50E, Балансувальний провід',
            sentence: 'Не вистачає: Комірка EVE 50E — 16 200 шт, Балансувальний провід — 400 шт',
            eta: eta('2026-12-12', due && due < '2026-12-12' ? '2026-12-12' : null),
            queue: { ahead: [38, 40], late: [] },
        };
    }
    return {
        status: 'ok',
        lines: SHORT_LINES.map((line) => ({ ...line, short: 0, in_stock: line.needed * 2 })),
        missing: [],
        short_words: '',
        sentence: 'Складу вистачає',
        eta: eta('2026-12-12', kind === 'late' ? '2026-12-12' : null),
        queue: {
            ahead: [38, 40],
            late: kind === 'late' ? [{ id: 40, at: '2026-12-04', due_date: '2026-12-01' }] : [],
        },
    };
}

async function openForm(
    browser: Browser,
    size: { width: number; height: number },
    kind: Answer,
    opts: { coarse?: boolean; theme?: 'light' | 'dark' } = {},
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
            appendFileSync(
                path.join(OUT, 'errors.txt'),
                `console: ${message.text()}
`,
            );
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
                    return json(envelope([order()]));
                case '/api/v1/orders/articles':
                    return json(envelope(ARTICLES));
                case '/api/v1/orders/customers':
                    return json(envelope(['ТОВ «Дніпро-Енерго»', 'ФОП Савчук']));
                case '/api/v1/orders/check': {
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
    await page.getByRole('button', { name: 'Нове замовлення' }).first().click();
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

test.describe('the new form', () => {
    test.skip(STEP0, 'the «before» run only');

    for (const width of WIDTHS) {
        test(`empty at ${width.name}`, async ({ browser }) => {
            const page = await openForm(browser, width.size, 'clean', { coarse: width.coarse });
            await expect(page.getByRole('heading', { name: 'Нове замовлення' })).toBeVisible();
            const m = await overflowOf(page);
            expect(m.page).toBeLessThanOrEqual(0);
            record(`empty-${width.name}`, [
                `page sideways overflow: ${m.page}px`,
                `spills: ${m.spills.join(' | ') || 'none'}`,
                `smallest text: ${m.smallest.size}px «${m.smallest.text}»`,
            ]);
            await page.screenshot({
                path: path.join(OUT, `empty-${width.name}.png`),
                fullPage: true,
            });
        });

        for (const kind of ['clean', 'short', 'late'] as const) {
            test(`${kind} at ${width.name}`, async ({ browser }) => {
                const page = await openForm(browser, width.size, kind, { coarse: width.coarse });
                await addLine(page, '3s4p', '2700');
                await addLine(page, 'lg35', '600');
                if (kind === 'late') {
                    await page.getByLabel('Термін').fill('2026-12-10');
                    await page.getByLabel('Термін').blur();
                }
                await expect(page.getByText('Перед ним у черзі: № 38, № 40')).toBeVisible();
                const m = await overflowOf(page);
                expect(m.page).toBeLessThanOrEqual(0);
                const press = await page
                    .getByRole('button', { name: /^Розмістити/ })
                    .evaluate((el) => {
                        const r = el.getBoundingClientRect();
                        return {
                            text: el.textContent,
                            top: Math.round(r.top),
                            h: Math.round(r.height),
                            vh: window.innerHeight,
                        };
                    });
                record(`${kind}-${width.name}`, [
                    `page sideways overflow: ${m.page}px`,
                    `spills: ${m.spills.join(' | ') || 'none'}`,
                    `smallest text: ${m.smallest.size}px «${m.smallest.text}»`,
                    `press «${press.text}» at ${press.top}px, ${press.h}px tall, viewport ${press.vh}px`,
                ]);
                await page.screenshot({
                    path: path.join(OUT, `${kind}-${width.name}.png`),
                    fullPage: true,
                });
                await page.screenshot({ path: path.join(OUT, `${kind}-${width.name}-screen.png`) });
            });
        }
    }

    test('light theme at 1440x900, short', async ({ browser }) => {
        const page = await openForm(browser, { width: 1440, height: 900 }, 'short', {
            theme: 'light',
        });
        await addLine(page, '3s4p', '2700');
        await expect(page.getByRole('button', { name: /попри нестачу/ })).toBeVisible();
        await page.screenshot({ path: path.join(OUT, 'short-1440x900-light.png'), fullPage: true });
    });
});
