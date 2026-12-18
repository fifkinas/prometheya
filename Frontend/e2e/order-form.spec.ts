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
 * the files after the placement, and a refusal standing at the field the
 * server names. Wave 2 adds the term typed as «дд.мм.рррр», the draft kept
 * in the browser across a reload with its token, «Почати з чистого»,
 * «Повторити замовлення» and the sign «№». One serial flow as the director
 * at 1440×900; the seed's `order_battery` has components and stock, `battery`
 * has none (the plant's cards today).
 *
 * Every step fails on a console error, and on any `/api/` answer of 4xx/5xx
 * the step does not expect. After each step a screenshot, and what the server
 * said goes into `walk.txt` — `U9A_LIVE_DIR` says where (default
 * e2e/.output/order-form-live, git-ignored). The orders it placed are
 * cancelled at the end, so no later flow sees an order in work.
 */

test.describe.configure({ mode: 'serial' });

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = process.env.U9A_LIVE_DIR?.trim() || path.join(HERE, '.output', 'order-form-live');
const SHOTS = path.join(OUT, 'shots');
const WALK = path.join(OUT, 'walk.txt');

// Fictional firms, not anybody on the plant's books.
const CUSTOMER = 'ТОВ «Тестовий замовник»';
const SECOND_CUSTOMER = 'ТОВ «Повторний замовник»';
const FIRST_QUANTITY = 120;
const CORRECTED_QUANTITY = 150;
const REFUSED_QUANTITY = 10;
const UNKNOWN_QUANTITY = 5;
const DRAFT_QUANTITY = 30;
const ORDERS = '/api/v1/orders';
const CHECK = '/api/v1/orders/check';
const ALREADY_PLACED = 'Це замовлення вже розміщено - оновіть список';
const NO_COMPONENTS =
    'не заповнено комплектуючі (Батареї → картка → Комплектуючі) - перевірку не виконано';
const UNREADABLE = 'Дата - день.місяць.рік, наприклад 12.12.2026';
const DRAFT_LINE = /^Чернетка від \d{2}\.\d{2} \d{2}:\d{2}/;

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
let placeRequests = 0;

let page: Page;
let baseline: Set<number>;
const placed: number[] = [];
let firstPress: { url: string; body: unknown } | null = null;
/** The order step 11 placed from a restored draft: steps 14 and 15 repeat it. */
let draftOrder = 0;

function note(line: string): void {
    appendFileSync(WALK, `${line}\n`);
}

async function shot(name: string): Promise<void> {
    await page.screenshot({ path: path.join(SHOTS, `${name}.png`), fullPage: true });
}

/** A Kyiv calendar day `days` from today, as the API writes it. */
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

/** «2026-12-16» → «16.12.2026», what a person types and the field reads. */
const dayText = (iso: string): string =>
    `${iso.slice(8, 10)}.${iso.slice(5, 7)}.${iso.slice(0, 4)}`;

/** «16.12.2026» → «16.12» — how the press and the sentences write a day. */
const dayMonth = (text: string): string => text.slice(0, 5);

/** An order's number in an accessible name or a text: «№», any space, the digits. */
const numbered = (id: number): RegExp => new RegExp(`№\\s${String(id)}(?!\\d)`);

/** Type into «Термін» key by key, as a person does, and leave the field. */
async function typeTerm(field: Locator, text: string): Promise<void> {
    await field.click();
    await field.fill('');
    await field.pressSequentially(text);
    await field.press('Tab');
}

async function placedIds(): Promise<number[]> {
    const response = await page.request.get(`${ORDERS}?status=placed`);
    expect(response.status(), await response.text()).toBe(200);
    const body = (await response.json()) as { data: { id: number }[] };
    return body.data.map((order) => order.id);
}

async function newOrders(): Promise<number[]> {
    // Ascending, as `placed` grows: the list answers in its own order.
    return (await placedIds()).filter((id) => !baseline.has(id)).sort((a, b) => a - b);
}

const isCheck = (request: Request) =>
    request.method() === 'POST' && new URL(request.url()).pathname === CHECK;
const isPlace = (request: Request) =>
    request.method() === 'POST' && new URL(request.url()).pathname === ORDERS;

const plant = () => page.getByRole('region', { name: 'Завод відповідає' });
const dueField = () => page.locator('#order-form-due_date');
const customerField = () => page.getByLabel('Замовник', { exact: true });
const qtyField = (article: string) =>
    page.getByLabel(`Кількість, шт - ${article}`, { exact: true });
const draftBand = () => page.getByText(DRAFT_LINE);
const pressButton = () => page.getByRole('button', { name: /^Розмістити замовлення:/ });

interface StoredDraft {
    token: string;
    customer: string;
    due: string;
    lines: { battery_id: number; quantity: string }[];
}

/** The draft this browser keeps for the signed-in director, or null. */
async function storedDraft(): Promise<StoredDraft | null> {
    return page.evaluate(() => {
        for (let i = 0; i < window.localStorage.length; i += 1) {
            const key = window.localStorage.key(i);
            if (key?.startsWith('orders:draft:')) {
                return JSON.parse(window.localStorage.getItem(key) ?? 'null') as StoredDraft;
            }
        }
        return null;
    });
}

/** The stored draft, which the step has just made sure exists. */
async function keptDraft(): Promise<StoredDraft> {
    const draft = await storedDraft();
    if (draft === null) throw new Error('no draft is stored');
    return draft;
}

/** Search, Enter on the highlighted match, the quantity typed into the line it lands in. */
async function addLine(fragment: string, article: string, quantity: number): Promise<void> {
    const search = page.getByRole('combobox', { name: 'Пошук виробу' });
    await search.click();
    await search.pressSequentially(fragment);
    const list = page.getByRole('listbox', { name: 'Пошук виробу' });
    await expect(list).toBeVisible();
    await expect(list.getByRole('option', { selected: true })).toContainText(article);
    await search.press('Enter');
    await expect(qtyField(article)).toBeFocused();
    await page.keyboard.type(String(quantity));
}

/**
 * The answer to the lines as they stand now: the check's 200 and the block
 * drawn from it. With `due`, only the check that asked about that term counts
 * — leaving «Термін» may first ask with the term as it was before.
 */
async function answered(trigger: () => Promise<void>, due?: string): Promise<void> {
    const asked = page.waitForResponse((r) => {
        if (!isCheck(r.request())) return false;
        if (due === undefined) return true;
        const body = r.request().postDataJSON() as { due_date?: string | null };
        return body.due_date === due;
    });
    await trigger();
    const response = await asked;
    expect(response.status(), await response.text()).toBe(200);
    await expect(plant().getByText('Очікуйте - рахуємо комплектуючі')).toBeHidden();
    await expect(plant().getByRole('button', { name: 'Запитати ще раз' })).toHaveCount(0);
}

async function openList(): Promise<void> {
    const list = page.waitForResponse(
        (r) =>
            r.request().method() === 'GET' &&
            new URL(r.url()).pathname === ORDERS &&
            r.status() === 200,
    );
    await page.goto('/panel/production/orders');
    await list;
    await expect(page.getByRole('button', { name: 'Нове замовлення' })).toBeVisible();
}

/** «Нове замовлення» from the list; the list first, since «Замовник» is prefilled from it. */
async function openNewForm(): Promise<void> {
    await openList();
    await page.getByRole('button', { name: 'Нове замовлення' }).click();
    await expect(page.getByRole('heading', { name: 'Нове замовлення' })).toBeVisible();
    await expect(page.getByRole('combobox', { name: 'Пошук виробу' })).toBeVisible();
}

/** «Почати з чистого» on whatever draft the form restored. */
async function startClean(): Promise<void> {
    await page.getByRole('button', { name: 'Почати з чистого' }).click();
    await expect(draftBand()).toHaveCount(0);
}

/** The order's page, opened from its row in the list. */
async function openOrder(id: number): Promise<void> {
    await openList();
    // «ЗВ-2»: orders in work are rows of the board «В роботі»; a row opens in
    // place, and «Відкрити замовлення» under it leads to the order page.
    const row = page.getByRole('button', { name: numbered(id) }).first();
    await row.click();
    await expect(row).toHaveAttribute('aria-expanded', 'true');
    await page.getByRole('button', { name: 'Відкрити замовлення', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Повторити замовлення' })).toBeVisible();
}

/** Press and expect a placed order; returns its id. */
async function placeNow(press: Locator): Promise<{ id: number; token: unknown }> {
    const sent = page.waitForRequest(isPlace);
    const answer = page.waitForResponse((r) => isPlace(r.request()));
    await press.click();
    const request = await sent;
    const response = await answer;
    expect(response.status(), await response.text()).toBe(200);
    const id = ((await response.json()) as { data: { id: number } }).data.id;
    placed.push(id);
    const body = request.postDataJSON() as { client_token?: unknown };
    return { id, token: body.client_token };
}

test.beforeAll(async ({ browser }) => {
    mkdirSync(SHOTS, { recursive: true });
    writeFileSync(WALK, '');
    const seed = readSeed();
    page = await desk(browser);
    await page.setViewportSize({ width: 1440, height: 900 });
    await loginAsDirector(page, seed);

    // Watched from here on: the sign-in's own probes are not the form's.
    page.on('request', (request) => {
        if (isPlace(request)) placeRequests += 1;
    });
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
    expected = () => false;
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
    await customerField().fill(CUSTOMER);
    await answered(() => addLine('order', name, FIRST_QUANTITY));
    await expect(qtyField(name)).toHaveValue(String(FIRST_QUANTITY));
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
        const text = await dueField().inputValue();
        expect(label).toBe(`Поставити термін ${dayMonth(text)}`);
        note(`step 4: pressed «${label}», «Термін» reads ${text}`);
    } else {
        const iso = kyivDay(21);
        await answered(() => typeTerm(dueField(), dayText(iso)), iso);
        await expect(dueField()).toHaveValue(dayText(iso));
        note(`step 4: no «Поставити термін» offered; typed ${dayText(iso)} into «Термін»`);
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
        page.getByText(numbered(order.id)).filter({ visible: true }).first(),
    ).toBeVisible();
    await expect(page.getByText(name).filter({ visible: true }).first()).toBeVisible();
    await expect(
        page.getByText(String(FIRST_QUANTITY), { exact: true }).filter({ visible: true }).first(),
    ).toBeVisible();
    expect(await newOrders()).toEqual([order.id]);
    // Placed: the draft is spent.
    expect(await storedDraft()).toBeNull();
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
        page.getByRole('heading', {
            name: new RegExp(`^Виправити замовлення ${numbered(id).source}`),
        }),
    ).toBeVisible();
    await qtyField(name).fill(String(CORRECTED_QUANTITY));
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
    // «Виправити» keeps no draft.
    expect(await storedDraft()).toBeNull();
    await shot('07-corrected');
});

test('8: a term in the past is refused at «Термін» in the server’s words, nothing placed', async () => {
    const { name } = readSeed().order_battery;
    await openNewForm();
    // D4: the customer of the newest order, typed once.
    await expect(customerField()).toHaveValue(CUSTOMER);
    await answered(() => addLine('order', name, REFUSED_QUANTITY));
    const yesterday = kyivDay(-1);
    await answered(() => typeTerm(dueField(), dayText(yesterday)), yesterday);
    await expect(dueField()).toHaveValue(dayText(yesterday));

    expected = (f) => f.method === 'POST' && f.path === ORDERS && f.status === 422;
    const answer = page.waitForResponse((r) => isPlace(r.request()));
    await page
        .getByRole('button', {
            name: `Розмістити замовлення: ${String(REFUSED_QUANTITY)} шт до ${dayMonth(dayText(yesterday))}`,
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
});

test('9: a card with no components says so, the press stays green and places', async () => {
    const { name } = readSeed().battery;
    await openNewForm();
    // Wave 2: step 8's refusal kept its draft, so the form opens on it; the
    // card without components must be the only line.
    await expect(draftBand()).toBeVisible();
    await startClean();
    // D4: the customer of the newest order, typed once.
    await expect(customerField()).toHaveValue(CUSTOMER);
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
    const { id } = await placeNow(press);
    note(`step 9: placed № ${String(id)}`);
    await expect(page.getByText(numbered(id)).filter({ visible: true }).first()).toBeVisible();
    expect(await newOrders()).toEqual(placed);
    await shot('09b-placed');
});

test('10: «Термін» reads «16.12» as the coming December, and refuses «32.13.2026» at the field', async () => {
    const { name } = readSeed().order_battery;
    await openNewForm();
    await expect(draftBand()).toHaveCount(0);
    await answered(() => addLine('order', name, 7));

    const today = kyivDay(0);
    const year = Number(today.slice(0, 4));
    const december = today <= `${String(year)}-12-16` ? year : year + 1;
    await typeTerm(dueField(), '16.12');
    await expect(dueField()).toHaveValue(`16.12.${String(december)}`);
    note(`step 10: «16.12» reads ${await dueField().inputValue()}`);

    await typeTerm(dueField(), '32.13.2026');
    await expect(dueField()).toHaveValue('32.13.2026');
    await expect(page.locator('#order-form-due_date-note')).toHaveText(UNREADABLE);
    await expect(dueField()).toHaveAttribute('aria-invalid', 'true');
    await shot('10-term-unreadable');

    const before = placeRequests;
    await pressButton().click();
    await expect(dueField()).toBeFocused();
    await expect(page.locator('#order-form-due_date-note')).toHaveText(UNREADABLE);
    // A placement would have gone out within this much; none may.
    await page.waitForTimeout(1500);
    expect(placeRequests).toBe(before);
    expect(await newOrders()).toEqual(placed);
    await shot('10b-press-refused-locally');
});

test('11: the draft survives a reload, and the press after it sends the stored token', async () => {
    const { name } = readSeed().order_battery;
    await openNewForm();
    // Step 10 left its draft.
    await expect(draftBand()).toBeVisible();
    await startClean();

    const term = kyivDay(25);
    await customerField().fill(SECOND_CUSTOMER);
    await answered(() => addLine('order', name, DRAFT_QUANTITY));
    await answered(() => typeTerm(dueField(), dayText(term)), term);
    await expect.poll(async () => (await storedDraft())?.due).toBe(term);
    const kept = await keptDraft();
    expect(kept.customer).toBe(SECOND_CUSTOMER);
    expect(kept.lines.map((line) => line.quantity)).toEqual([String(DRAFT_QUANTITY)]);

    await page.reload();
    await page.getByRole('button', { name: 'Нове замовлення' }).click();
    await expect(draftBand()).toBeVisible();
    // Since 3e8d275d the band is a `DotRow`: the time, a hidden «·» and the
    // button are separate nodes, so the button is found inside the band.
    await expect(
        page
            .getByRole('status')
            .filter({ has: draftBand() })
            .getByRole('button', { name: 'Почати з чистого' }),
    ).toBeVisible();
    note(`step 11 band: ${(await draftBand().innerText()).trim()}`);
    await expect(customerField()).toHaveValue(SECOND_CUSTOMER);
    await expect(qtyField(name)).toHaveValue(String(DRAFT_QUANTITY));
    await expect(dueField()).toHaveValue(dayText(term));
    await shot('11-draft-restored');

    const { id, token } = await placeNow(pressButton());
    expect(token).toBe(kept.token);
    draftOrder = id;
    note(`step 11: placed № ${String(id)} with the stored token`);
    expect(await newOrders()).toEqual(placed);
    expect(await storedDraft()).toBeNull();

    await openNewForm();
    await expect(draftBand()).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^Прибрати / })).toHaveCount(0);
    await expect(dueField()).toHaveValue('');
    await shot('11b-new-form-empty');
});

test('12: «Почати з чистого» empties the form and the stored draft, and a new token is minted', async () => {
    const { name } = readSeed().order_battery;
    await answered(() => addLine('order', name, 3));
    await expect.poll(async () => (await storedDraft())?.lines.length).toBe(1);
    const first = (await keptDraft()).token;

    await page.reload();
    await page.getByRole('button', { name: 'Нове замовлення' }).click();
    await expect(draftBand()).toBeVisible();
    await expect(qtyField(name)).toHaveValue('3');
    await startClean();
    await expect(qtyField(name)).toHaveCount(0);
    await expect(dueField()).toHaveValue('');
    expect(await storedDraft()).toBeNull();

    await answered(() => addLine('order', name, 3));
    await expect.poll(async () => (await storedDraft())?.lines.length).toBe(1);
    const second = (await keptDraft()).token;
    expect(second).not.toBe(first);
    await shot('12-start-clean');
});

test('13: a refusal keeps the draft', async () => {
    const { name } = readSeed().order_battery;
    // Step 12's clean start emptied «Замовник» too; without it the server
    // refuses the customer before it reads the term.
    await customerField().fill(CUSTOMER);
    const yesterday = kyivDay(-1);
    await answered(() => typeTerm(dueField(), dayText(yesterday)), yesterday);

    expected = (f) => f.method === 'POST' && f.path === ORDERS && f.status === 422;
    const answer = page.waitForResponse((r) => isPlace(r.request()));
    await pressButton().click();
    const response = await answer;
    expect(response.status()).toBe(422);
    await expect(page.locator('#order-form-due_date-note')).toHaveText(
        String(((await response.json()) as { detail?: unknown }).detail),
    );
    const kept = await storedDraft();
    expect(kept?.lines.map((line) => line.quantity)).toEqual(['3']);
    expect(kept?.due).toBe(yesterday);

    await page.reload();
    await page.getByRole('button', { name: 'Нове замовлення' }).click();
    await expect(draftBand()).toBeVisible();
    await expect(qtyField(name)).toHaveValue('3');
    await expect(dueField()).toHaveValue(dayText(yesterday));
    expect(await newOrders()).toEqual(placed);
    await shot('13-refusal-kept-draft');
    // The next step repeats an order with no draft stored.
    await startClean();
    expect(await storedDraft()).toBeNull();
});

test('14: «Повторити замовлення» opens a new order with the customer and lines, and places one more', async () => {
    const { name } = readSeed().order_battery;
    await openOrder(draftOrder);
    await page.getByRole('button', { name: 'Повторити замовлення' }).click();
    await expect(page.getByRole('heading', { name: 'Нове замовлення' })).toBeVisible();
    await expect(customerField()).toHaveValue(SECOND_CUSTOMER);
    await expect(qtyField(name)).toHaveValue(String(DRAFT_QUANTITY));
    await expect(dueField()).toHaveValue('');
    await expect(page.getByLabel('Номер замовлення у замовника', { exact: true })).toHaveValue('');
    await expect(page.getByLabel('Примітка', { exact: true })).toHaveValue('');
    await expect(page.getByRole('button', { name: /^Прибрати / })).toHaveCount(1);
    await expect(plant().getByText('Складу вистачає')).toBeVisible();
    await shot('14-repeat-prefilled');

    const { id } = await placeNow(
        page.getByRole('button', {
            name: `Розмістити замовлення: ${String(DRAFT_QUANTITY)} шт`,
            exact: true,
        }),
    );
    note(`step 14: «Повторити замовлення» on № ${String(draftOrder)} placed № ${String(id)}`);
    expect(await newOrders()).toEqual(placed);
});

test('15: «Повторити замовлення» with a draft stored asks in place, and both answers work', async () => {
    const { name } = readSeed().battery;
    const order = readSeed().order_battery.name;
    await openNewForm();
    await answered(() => addLine(name, name, 4));
    await expect.poll(async () => (await storedDraft())?.lines.length).toBe(1);

    const ask = async () => {
        await openOrder(draftOrder);
        await page.getByRole('button', { name: 'Повторити замовлення' }).click();
        const asked = page.getByRole('group', { name: 'Чернетка нового замовлення' });
        await expect(asked).toBeVisible();
        await expect(asked).toContainText(/^Є чернетка від \d{2}\.\d{2} \d{2}:\d{2}/);
        await expect(
            asked.getByRole('button', { name: 'Замінити її цим замовленням' }),
        ).toBeVisible();
        await expect(asked.getByRole('button', { name: 'Відкрити чернетку' })).toBeVisible();
        await expect(page.getByRole('dialog')).toHaveCount(0);
        return asked;
    };

    let asked = await ask();
    note(`step 15 asked: ${(await asked.innerText()).replace(/\s*\n\s*/g, ' · ')}`);
    await shot('15-asked-in-place');
    await asked.getByRole('button', { name: 'Відкрити чернетку' }).click();
    await expect(draftBand()).toBeVisible();
    await expect(qtyField(name)).toHaveValue('4');
    await expect(qtyField(order)).toHaveCount(0);
    await shot('15b-draft-opened');

    asked = await ask();
    await asked.getByRole('button', { name: 'Замінити її цим замовленням' }).click();
    await expect(page.getByRole('heading', { name: 'Нове замовлення' })).toBeVisible();
    await expect(customerField()).toHaveValue(SECOND_CUSTOMER);
    await expect(qtyField(order)).toHaveValue(String(DRAFT_QUANTITY));
    await expect(qtyField(name)).toHaveCount(0);
    await expect
        .poll(async () => (await storedDraft())?.lines.map((line) => line.quantity))
        .toEqual([String(DRAFT_QUANTITY)]);
    await shot('15c-draft-replaced');
});

test('16: two files with their kinds attach after the placement, or the failed one is named', async () => {
    const { name } = readSeed().order_battery;
    await openNewForm();
    // Step 15 left the replaced draft.
    await expect(draftBand()).toBeVisible();
    await startClean();
    await answered(() => addLine('order', name, 2));

    const pdf = Buffer.from(
        '%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n' +
            '2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n' +
            '3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n' +
            'trailer<</Root 1 0 R>>\n%%EOF\n',
    );
    const input = page.getByLabel('Файли до замовлення');
    await input.setInputFiles({ name: 'nakladna.pdf', mimeType: 'application/pdf', buffer: pdf });
    const pdfRow = page.getByRole('listitem').filter({ hasText: 'nakladna.pdf' });
    await expect(pdfRow).toContainText('1 КБ');
    await expect(pdfRow.getByLabel('Що це за файл: nakladna.pdf')).toHaveValue('invoice');
    await expect(
        pdfRow.getByLabel('Що це за файл: nakladna.pdf').locator('option:checked'),
    ).toHaveText('Накладна');
    await expect(pdfRow.getByRole('button', { name: 'Прибрати файл nakladna.pdf' })).toBeVisible();

    await input.setInputFiles({
        name: 'dovidka.txt',
        mimeType: 'text/plain',
        buffer: Buffer.from('Довідка до замовлення\n'),
    });
    const txtRow = page.getByRole('listitem').filter({ hasText: 'dovidka.txt' });
    await expect(txtRow.getByLabel('Що це за файл: dovidka.txt')).toHaveValue('other');
    await expect(
        txtRow.getByLabel('Що це за файл: dovidka.txt').locator('option:checked'),
    ).toHaveText('Інший документ');
    await expect(txtRow.getByRole('button', { name: 'Прибрати файл dovidka.txt' })).toBeVisible();
    await shot('16-two-files');

    const uploads: string[] = [];
    const onUpload = async (response: import('@playwright/test').Response) => {
        if (!/\/api\/v1\/orders\/\d+\/files/.test(response.url())) return;
        if (response.request().method() !== 'POST') return;
        uploads.push(
            `${new URL(response.url()).search} → ${String(response.status())} ${await response.text()}`,
        );
    };
    page.on('response', onUpload);
    // A file the server refuses is the designed path: named on the order page.
    expected = (f) =>
        f.method === 'POST' &&
        /^\/api\/v1\/orders\/\d+\/files$/.test(f.path) &&
        f.status >= 400 &&
        f.status < 500;
    const { id } = await placeNow(pressButton());
    await expect(page.getByRole('button', { name: 'Повторити замовлення' })).toBeVisible();
    await expect.poll(() => uploads.length).toBe(2);
    page.off('response', onUpload);
    for (const line of uploads) note(`step 16 upload: ${line}`);

    const failed = page.getByRole('alert').filter({ hasText: 'файли не прикріпилися' });
    if ((await failed.count()) > 0)
        note(`step 16 named: ${(await failed.innerText()).replace(/\s*\n\s*/g, ' | ')}`);
    else note('step 16 named: nothing failed');
    const detail = await page.request.get(`${ORDERS}/${String(id)}`);
    const files = (
        (await detail.json()) as {
            data: { files?: { name?: string; filename?: string; kind: string }[] };
        }
    ).data.files;
    note(
        `step 16 stored: ${JSON.stringify((files ?? []).map((f) => ({ name: f.name ?? f.filename, kind: f.kind })))}`,
    );
    // Each file is either listed on the page or named as failed.
    for (const file of ['nakladna.pdf', 'dovidka.txt']) {
        await expect(page.getByText(file).filter({ visible: true }).first()).toBeVisible();
    }
    await shot('16b-order-files');
    expect(await newOrders()).toEqual(placed);
});

/** The no-break space `OrderNo` puts between the sign and the digits. */
const NBSP = String.fromCharCode(160);

/** How «№ {id}» is drawn: the sign and the digits, each element's face. */
async function signShape(id: number) {
    return page.evaluate((wanted) => {
        const digits = [...document.querySelectorAll('span')].filter(
            (el) => el.textContent === String(wanted) && el.previousSibling !== null,
        );
        for (const el of digits) {
            const holder = el.parentElement;
            const sign = holder?.firstElementChild;
            if (!holder || !sign || sign === el || sign.textContent !== '№') continue;
            if (!el.offsetParent) continue;
            return {
                text: holder.textContent,
                signFont: getComputedStyle(sign).fontFamily,
                digitsFont: getComputedStyle(el).fontFamily,
                digitsMono: el.classList.contains('font-mono'),
                signInMono: sign.closest('.font-mono') !== null,
            };
        }
        return null;
    }, id);
}

test('17: «№» is drawn as a sign beside the digits, in the list and on the page', async () => {
    const id = placed[placed.length - 1] ?? 0;
    const onPage = await signShape(id);
    note(`step 17 page: ${JSON.stringify(onPage)}`);
    expect(onPage).not.toBeNull();
    expect(onPage?.text).toBe(`№${NBSP}${String(id)}`);
    expect(onPage?.digitsMono).toBe(true);
    expect(onPage?.signInMono).toBe(false);
    expect(onPage?.signFont).not.toBe(onPage?.digitsFont);

    await openList();
    const inList = await signShape(id);
    note(`step 17 list: ${JSON.stringify(inList)}`);
    expect(inList).not.toBeNull();
    expect(inList?.text).toBe(`№${NBSP}${String(id)}`);
    expect(inList?.digitsMono).toBe(true);
    expect(inList?.signInMono).toBe(false);
    expect(inList?.signFont).not.toBe(inList?.digitsFont);
    await shot('17-sign-in-list');
});
