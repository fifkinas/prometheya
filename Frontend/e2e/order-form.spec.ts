import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test, type Locator, type Page, type Request } from '@playwright/test';

import { desk, loginAsDirector, readSeed } from './fixtures.ts';

/**
 * «У-9a»: the new order form walked against the REAL server, nothing mocked.
 *
 * `order-form-fit.spec.ts` measures the form against answers it writes itself;
 * this one proves that the form and the routes agree — `GET /orders/articles`,
 * `POST /orders/check` («Завод відповідає»), `POST /orders` with its
 * `client_token` (one press, one order), `PUT /orders/{id}` («Виправити»),
 * and a refusal standing at the field the server names. One serial flow as
 * the director at 1440×900; the seed's `order_battery` has components and
 * stock, `battery` has none (the plant's cards today).
 *
 * Every step fails on a console error, and on any `/api/` answer of 4xx/5xx
 * the step does not expect. After each step a screenshot, and what the server
 * said goes into `walk.txt` — `U9A_LIVE_DIR` says where (default
 * e2e/.output/order-form-live, git-ignored). The orders it placed are
 * cancelled at the end, so no later flow sees an order in work.
 */

// Playwright's `locale` does not reach the browser's own date field; the
// browser's UI language does, so the field takes «дд.мм.рррр» from the keys.
test.use({ launchOptions: { args: ['--lang=uk-UA'] } });
test.describe.configure({ mode: 'serial' });

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = process.env.U9A_LIVE_DIR?.trim() || path.join(HERE, '.output', 'order-form-live');
const SHOTS = path.join(OUT, 'shots');
const WALK = path.join(OUT, 'walk.txt');

// A fictional firm, not anybody on the plant's books.
const CUSTOMER = 'ТОВ «Тестовий замовник»';
const FIRST_QUANTITY = 120;
const CORRECTED_QUANTITY = 150;
const REFUSED_QUANTITY = 10;
const UNKNOWN_QUANTITY = 5;
const ORDERS = '/api/v1/orders';
const CHECK = '/api/v1/orders/check';
const ALREADY_PLACED = 'Це замовлення вже розміщено — оновіть список';
const NO_COMPONENTS =
    'не заповнено комплектуючі (Батареї → картка → Комплектуючі) — перевірку не виконано';

interface Failure {
    method: string;
    path: string;
    status: number;
}

/** The answers a step expects to be refusals; anything else 4xx/5xx fails it. */
let expected: (failure: Failure) => boolean = () => false;
const unexpected: Failure[] = [];
const refusedUrls = new Set<string>();
const consoleErrors: string[] = [];

let page: Page;
let baseline: Set<number>;
const placed: number[] = [];
let firstPress: { url: string; body: unknown } | null = null;

function note(line: string): void {
    appendFileSync(WALK, `${line}\n`);
}

async function shot(name: string): Promise<void> {
    await page.screenshot({ path: path.join(SHOTS, `${name}.png`), fullPage: true });
}

/** A Kyiv calendar day `days` from today, as the API and the date field's value write it. */
function kyivDay(days: number): string {
    const parts = new Intl.DateTimeFormat('en-CA', {
        timeZone: 'Europe/Kyiv',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
    }).format(new Date());
    const day = new Date(`${parts}T12:00:00Z`);
    day.setUTCDate(day.getUTCDate() + days);
    return day.toISOString().slice(0, 10);
}

/** «12.12» — how the form's sentences and the press write a day. */
const dayMonth = (iso: string): string => `${iso.slice(8, 10)}.${iso.slice(5, 7)}`;

/** Type a day into the date field the way a person does: the digits, field by field. */
async function typeDay(field: Locator, iso: string): Promise<void> {
    await field.focus();
    await field.pressSequentially(`${iso.slice(8, 10)}${iso.slice(5, 7)}${iso.slice(0, 4)}`);
    await field.press('Tab');
}

async function placedIds(): Promise<number[]> {
    const response = await page.request.get(`${ORDERS}?status=placed`);
    expect(response.status(), await response.text()).toBe(200);
    const body = (await response.json()) as { data: { id: number }[] };
    return body.data.map((order) => order.id);
}

async function newOrders(): Promise<number[]> {
    return (await placedIds()).filter((id) => !baseline.has(id));
}

const isCheck = (request: Request) =>
    request.method() === 'POST' && new URL(request.url()).pathname === CHECK;
const isPlace = (request: Request) =>
    request.method() === 'POST' && new URL(request.url()).pathname === ORDERS;

const plant = () => page.getByRole('region', { name: 'Завод відповідає' });
const dueField = () => page.locator('#order-form-due_date');

/** Search, Enter on the highlighted match, the quantity typed into the line it lands in. */
async function addLine(fragment: string, article: string, quantity: number): Promise<void> {
    const search = page.getByRole('combobox', { name: 'Пошук виробу' });
    await search.click();
    await search.pressSequentially(fragment);
    const list = page.getByRole('listbox', { name: 'Пошук виробу' });
    await expect(list).toBeVisible();
    await expect(list.getByRole('option', { selected: true })).toContainText(article);
    await search.press('Enter');
    const qty = page.getByLabel(`Кількість, шт — ${article}`, { exact: true });
    await expect(qty).toBeFocused();
    await page.keyboard.type(String(quantity));
}

/** The answer to the lines as they stand now: the check's 200 and the block drawn from it. */
async function answered(trigger: () => Promise<void>): Promise<void> {
    const asked = page.waitForResponse((r) => isCheck(r.request()));
    await trigger();
    const response = await asked;
    expect(response.status(), await response.text()).toBe(200);
    await expect(plant().getByText('Очікуйте — рахуємо комплектуючі')).toBeHidden();
    await expect(plant().getByRole('button', { name: 'Запитати ще раз' })).toHaveCount(0);
}

async function openNewForm(): Promise<void> {
    // The list first: «Замовник» is prefilled from the newest order it holds.
    const list = page.waitForResponse(
        (r) =>
            r.request().method() === 'GET' &&
            new URL(r.url()).pathname === ORDERS &&
            r.status() === 200,
    );
    await page.goto('/panel/production/orders');
    await list;
    await expect(
        page.getByRole('heading', { name: 'Замовлення' }).filter({ visible: true }).first(),
    ).toBeVisible();
    await page.getByRole('button', { name: 'Нове замовлення' }).click();
    await expect(page.getByRole('heading', { name: 'Нове замовлення' })).toBeVisible();
    await expect(page.getByRole('combobox', { name: 'Пошук виробу' })).toBeVisible();
}

test.beforeAll(async ({ browser }) => {
    mkdirSync(SHOTS, { recursive: true });
    writeFileSync(WALK, '');
    const seed = readSeed();
    page = await desk(browser);
    await page.setViewportSize({ width: 1440, height: 900 });
    await loginAsDirector(page, seed);

    // Watched from here on: the sign-in's own probes are not the form's.
    page.on('response', (response) => {
        const url = new URL(response.url());
        if (!url.pathname.startsWith('/api/') || response.status() < 400) return;
        const failure = {
            method: response.request().method(),
            path: url.pathname,
            status: response.status(),
        };
        if (expected(failure)) refusedUrls.add(response.url());
        else unexpected.push(failure);
    });
    page.on('console', (message) => {
        if (message.type() !== 'error') return;
        // The browser's own line for an answer the step expected to be a
        // refusal; it may come before or after the response event.
        const at = message.location().url;
        const status = /status of (\d{3})/.exec(message.text())?.[1];
        if (refusedUrls.has(at)) return;
        if (at && status) {
            const failure = { method: 'POST', path: new URL(at).pathname, status: Number(status) };
            if (expected(failure)) return;
        }
        consoleErrors.push(`${message.text()} @ ${at}`);
    });
    page.on('pageerror', (error) => consoleErrors.push(`pageerror: ${error.message}`));

    baseline = new Set(await placedIds());
});

test.afterEach(() => {
    expect(unexpected, 'an /api/ answer of 4xx/5xx no step expected').toEqual([]);
    expect(consoleErrors, 'console errors').toEqual([]);
});

test.afterAll(async () => {
    // Out of the queue again: a later flow's pickers list the orders in work.
    for (const id of placed) {
        const response = await page.request.post(`${ORDERS}/${String(id)}/cancel`, {
            data: { reason: 'e2e' },
        });
        note(`cleanup: cancel № ${String(id)} → ${String(response.status())}`);
    }
    await page.context().close();
});

test('1: «Нове замовлення» opens the new form', async () => {
    await openNewForm();
    await shot('01-new-form');
});

test('2: the search finds a seeded article, Enter adds it, the quantity is typed', async () => {
    const { name } = readSeed().order_battery;
    await page.getByLabel('Замовник', { exact: true }).fill(CUSTOMER);
    await answered(() => addLine('order', name, FIRST_QUANTITY));
    await expect(page.getByLabel(`Кількість, шт — ${name}`, { exact: true })).toHaveValue(
        String(FIRST_QUANTITY),
    );
    await shot('02-line-added');
});

test('3: «Завод відповідає» answers from the real server', async () => {
    const block = plant();
    await expect(block.getByText('Складу вистачає')).toBeVisible();
    note(`step 3 shelf: ${(await block.locator('#order-form-plant-first').innerText()).trim()}`);
    note(`step 3 block: ${(await block.innerText()).replace(/\s*\n\s*/g, ' | ')}`);
    await shot('03-plant-answers');
});

test('4: the offered term is set, or a term three weeks ahead is typed', async () => {
    const block = plant();
    const offer = block.getByRole('button', { name: /^Поставити термін / });
    if ((await offer.count()) > 0) {
        const label = (await offer.first().innerText()).trim();
        await answered(() => offer.first().click());
        const iso = await dueField().inputValue();
        expect(label).toBe(`Поставити термін ${dayMonth(iso)}`);
        note(`step 4: pressed «${label}», «Термін» = ${iso}`);
    } else {
        const iso = kyivDay(21);
        await answered(() => typeDay(dueField(), iso));
        await expect(dueField()).toHaveValue(iso);
        note(`step 4: no «Поставити термін» offered; typed ${iso} into «Термін»`);
    }
    // No warning about the term is left standing.
    await expect(
        block
            .getByRole('status')
            .filter({ hasText: /не встигне|без запізнень|пізніше свого терміну/ }),
    ).toHaveCount(0);
    note(`step 4 block: ${(await block.innerText()).replace(/\s*\n\s*/g, ' | ')}`);
    await shot('04-term-set');
});

test('5: the press places one order, which opens with its number, article and quantity', async () => {
    const { name } = readSeed().order_battery;
    const due = await dueField().inputValue();
    const press = page.getByRole('button', {
        name: `Розмістити замовлення: ${String(FIRST_QUANTITY)} шт до ${dayMonth(due)}`,
    });
    const sent = page.waitForRequest(isPlace);
    const answer = page.waitForResponse((r) => isPlace(r.request()));
    await press.click();
    const request = await sent;
    const response = await answer;
    expect(response.status(), await response.text()).toBe(200);
    firstPress = { url: request.url(), body: request.postDataJSON() as unknown };
    const order = ((await response.json()) as { data: { id: number; order_number: string } }).data;
    placed.push(order.id);
    note(`step 5: placed № ${String(order.id)} (${order.order_number})`);

    await expect(
        page
            .getByText(`№ ${String(order.id)}`)
            .filter({ visible: true })
            .first(),
    ).toBeVisible();
    await expect(page.getByText(name).filter({ visible: true }).first()).toBeVisible();
    await expect(
        page.getByText(String(FIRST_QUANTITY), { exact: true }).filter({ visible: true }).first(),
    ).toBeVisible();
    expect(await newOrders()).toEqual([order.id]);
    await shot('05-placed');
});

test('6: the same press again with the same client_token is still one order', async () => {
    expect(firstPress).not.toBeNull();
    const press = firstPress as { url: string; body: { client_token?: string } };
    expect(press.body.client_token, 'the press carries its token').toBeTruthy();
    const again = await page.request.post(press.url, { data: press.body });
    const text = await again.text();
    if (again.status() === 200) {
        const id = (JSON.parse(text) as { data: { id: number } }).data.id;
        expect(id).toBe(placed[0]);
        note(`step 6: the repeat answered 200 with the same order № ${String(id)}`);
    } else {
        expect(again.status(), text).toBe(409);
        expect(text).toContain(ALREADY_PLACED);
        note(`step 6: the repeat answered 409 «${ALREADY_PLACED}»`);
    }
    expect(await newOrders()).toEqual(placed);
    await shot('06-one-press-one-order');
});

test('7: «Виправити» changes the quantity with an explanation, and the page shows it', async () => {
    const { name } = readSeed().order_battery;
    const id = placed[0] ?? 0;
    await page.getByRole('button', { name: 'Виправити' }).click();
    await expect(
        page.getByRole('heading', { name: `Виправити замовлення № ${String(id)}` }),
    ).toBeVisible();
    await page
        .getByLabel(`Кількість, шт — ${name}`, { exact: true })
        .fill(String(CORRECTED_QUANTITY));
    await page.getByLabel('Пояснення до зміни').fill('Перевірка');
    const saved = page.waitForResponse(
        (r) =>
            r.request().method() === 'PUT' &&
            new URL(r.url()).pathname === `${ORDERS}/${String(id)}`,
    );
    await page.getByRole('button', { name: 'Зберегти зміни' }).click();
    const response = await saved;
    expect(response.status(), await response.text()).toBe(200);
    await expect(page.getByRole('button', { name: 'Виправити' })).toBeVisible();
    await expect(
        page
            .getByText(String(CORRECTED_QUANTITY), { exact: true })
            .filter({ visible: true })
            .first(),
    ).toBeVisible();
    const detail = await page.request.get(`${ORDERS}/${String(id)}`);
    const items = ((await detail.json()) as { data: { items: { quantity: number }[] } }).data.items;
    expect(items.map((item) => item.quantity)).toEqual([CORRECTED_QUANTITY]);
    await shot('07-corrected');
});

test('8: a term in the past is refused at «Термін» in the server’s words, nothing placed', async () => {
    const { name } = readSeed().order_battery;
    await openNewForm();
    // D4: the customer of the newest order, typed once.
    await expect(page.getByLabel('Замовник', { exact: true })).toHaveValue(CUSTOMER);
    await answered(() => addLine('order', name, REFUSED_QUANTITY));
    const yesterday = kyivDay(-1);
    await answered(() => typeDay(dueField(), yesterday));
    await expect(dueField()).toHaveValue(yesterday);

    expected = (f) => f.method === 'POST' && f.path === ORDERS && f.status === 422;
    const answer = page.waitForResponse((r) => isPlace(r.request()));
    await page
        .getByRole('button', {
            name: `Розмістити замовлення: ${String(REFUSED_QUANTITY)} шт до ${dayMonth(yesterday)}`,
        })
        .click();
    const response = await answer;
    const body = (await response.json()) as { detail?: unknown; where?: unknown };
    expect(response.status(), JSON.stringify(body)).toBe(422);
    const words = String(body.detail);
    note(`step 8: refused 422 «${words}», where ${JSON.stringify(body.where)}`);
    await expect(page.locator('#order-form-due_date-note')).toHaveText(words);
    await expect(page.locator('#order-form-due_date-note')).toHaveAttribute('role', 'alert');
    expect(await newOrders()).toEqual(placed);
    await shot('08-refused-at-term');
    expected = () => false;
});

test('9: a card with no components says so, the press stays green and places', async () => {
    const { name } = readSeed().battery;
    await openNewForm();
    // D4: the customer of the newest order, typed once.
    await expect(page.getByLabel('Замовник', { exact: true })).toHaveValue(CUSTOMER);
    await answered(() => addLine(name, name, UNKNOWN_QUANTITY));
    const shelf = plant().locator('#order-form-plant-first');
    await expect(shelf).toContainText(NO_COMPONENTS);
    note(`step 9 shelf: ${(await shelf.innerText()).trim()}`);
    note(`step 9 block: ${(await plant().innerText()).replace(/\s*\n\s*/g, ' | ')}`);

    const press = page.getByRole('button', {
        name: `Розмістити замовлення: ${String(UNKNOWN_QUANTITY)} шт`,
    });
    await expect(press).toHaveClass(/bg-success/);
    await shot('09-no-components');
    const answer = page.waitForResponse((r) => isPlace(r.request()));
    await press.click();
    const response = await answer;
    expect(response.status(), await response.text()).toBe(200);
    const id = ((await response.json()) as { data: { id: number } }).data.id;
    placed.push(id);
    note(`step 9: placed № ${String(id)}`);
    await expect(
        page
            .getByText(`№ ${String(id)}`)
            .filter({ visible: true })
            .first(),
    ).toBeVisible();
    expect(await newOrders()).toEqual(placed);
    await shot('09b-placed');
});
