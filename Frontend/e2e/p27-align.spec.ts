import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';

import { devices, expect, test, type Browser, type Page } from '@playwright/test';

import { readSeed, signIn } from './fixtures.ts';
import { BASE_URL } from './stack.ts';

/**
 * «Р-27» pass 2: the alignment the approved pictures promise, measured in a
 * real browser rather than read off a screenshot.
 *
 * The phone at 360×800 and 390×844, as the seed's «forecast» welder (seated,
 * six welds this morning): the three cards share both edges to a pixel, the
 * hero figures are tabular, «До норми» stays on one line, the table card
 * offers «Пересісти» and «Звільнити стіл», the four dock items are one width,
 * nothing scrolls sideways, and the badge's symbol is the screen less the two
 * 16 px gutters. The attendance screen at 1280×800 and 1440×900: every state
 * chip ends on one right edge, every hours field starts on one left edge,
 * every name starts on one left edge, the two hours boxes are one width, the
 * welder's row says today's output and the forecast, and one tick raises the
 * selection bar inside the window; at 360×800 nothing scrolls sideways and
 * the hours stay on screen.
 *
 * Every number measured goes to `E2E_ALIGN_OUT` (one line each), so the
 * report quotes what the browser said, not what the test expected.
 */
const OUT = process.env.E2E_ALIGN_OUT ?? resolve('e2e/.output/align.txt');
mkdirSync(dirname(OUT), { recursive: true });
writeFileSync(OUT, '');
const note = (line: string) => appendFileSync(OUT, `${line}\n`);

const CONTEXT = {
    baseURL: BASE_URL,
    locale: 'uk-UA',
    timezoneId: 'Europe/Kyiv',
    serviceWorkers: 'block' as const,
    // The pictures and the measures are of the settled screen, never of a
    // frame in the middle of a sub-screen sliding in.
    reducedMotion: 'reduce' as const,
};

async function phoneAt(browser: Browser, cookie: string, width: number, height: number) {
    const context = await browser.newContext({
        ...devices['Pixel 7'],
        ...CONTEXT,
        viewport: { width, height },
    });
    await signIn(context, cookie);
    return context.newPage();
}

async function deskAt(browser: Browser, cookie: string, width: number, height: number) {
    const context = await browser.newContext({
        ...devices['Desktop Chrome'],
        ...CONTEXT,
        viewport: { width, height },
    });
    await signIn(context, cookie);
    return context.newPage();
}

/** Every finite animation and transition on the page has run to its end. */
async function settled(page: Page) {
    await page.evaluate(() =>
        Promise.all(
            document
                .getAnimations()
                .filter((a) => a.effect?.getComputedTiming().iterations !== Infinity)
                .map((a) => a.finished.catch(() => undefined)),
        ),
    );
}

/** How far the page scrolls sideways: zero is the only right answer. */
const sideScroll = (page: Page) =>
    page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

const spread = (values: number[]) => Math.max(...values) - Math.min(...values);

const FORECAST_ROW = 'e2e_Зварник Прогнозний';

/**
 * Seat the «forecast» welder after the backend is up. The seed writes his seat
 * before the stack boots, and the boot's `close_stale_bindings` («О-9»,
 * docs/stations.md) frees every seat taken before today's 06:00 Kyiv, so a
 * run at night met a free table. Taken here it is a seat of today, after the
 * boot, at any hour; by day the seed's seat is still his and this keeps it.
 */
test.beforeAll(async ({ browser }) => {
    const seed = readSeed();
    const page = await phoneAt(browser, seed.people.forecast.cookie, 390, 844);
    const response = await page.request.post('/api/v1/production/bind', {
        data: { workplace_code: seed.workplaces.forecast.code },
    });
    expect(response.status(), await response.text()).toBe(200);
    await page.context().close();
});

for (const [width, height] of [
    [360, 800],
    [390, 844],
] as const) {
    test(`the phone cabinet lines up at ${width}×${height}`, async ({ browser }) => {
        const seed = readSeed();
        const page = await phoneAt(browser, seed.people.forecast.cookie, width, height);
        await page.goto('/cabinet');
        await expect(page.getByRole('tab', { name: 'Сьогодні' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
        await expect(page.locator('[data-card="pay"] [data-hero]')).toBeVisible();
        await expect(page.locator('[data-card="today"] [data-hero]')).toBeVisible();

        const cards = await page.locator('[data-card]').evaluateAll((nodes) =>
            nodes.map((n) => {
                const r = n.getBoundingClientRect();
                return { left: r.left, right: r.right };
            }),
        );
        expect(cards).toHaveLength(3);
        const lefts = spread(cards.map((c) => c.left));
        const rights = spread(cards.map((c) => c.right));
        note(`phone ${width}x${height}: card left edges spread ${lefts.toFixed(2)} px`);
        note(`phone ${width}x${height}: card right edges spread ${rights.toFixed(2)} px`);
        expect(lefts).toBeLessThanOrEqual(1);
        expect(rights).toBeLessThanOrEqual(1);

        const numeric = await page
            .locator('[data-hero]')
            .evaluateAll((nodes) => nodes.map((n) => getComputedStyle(n).fontVariantNumeric));
        note(`phone ${width}x${height}: hero font-variant-numeric ${numeric.join(' | ')}`);
        for (const value of numeric) expect(value).toContain('tabular-nums');
        const hero = await page.locator('[data-card="today"] [data-hero]').innerText();
        note(`phone ${width}x${height}: «Сьогодні» hero ${hero.replace(/\s+/g, ' ')}`);

        // The norm's main line: drawn for a seated welder with a tempo, one line high.
        const normLine = page.locator('[data-norm-line]');
        await expect(normLine).toBeVisible();
        const lines = await normLine.evaluate((n) => {
            const lh = parseFloat(getComputedStyle(n).lineHeight);
            return Math.round(n.getBoundingClientRect().height / lh);
        });
        note(
            `phone ${width}x${height}: «До норми» line «${(await normLine.innerText()).replace(/\s+/g, ' ')}», ${lines} line(s)`,
        );
        expect(lines).toBe(1);

        const table = page.locator('[data-card="table"]');
        await expect(table.getByRole('button', { name: 'Пересісти' })).toBeVisible();
        await expect(table.getByRole('button', { name: 'Звільнити стіл' })).toBeVisible();

        const dock = await page
            .locator('[data-dock] [role="tab"]')
            .evaluateAll((nodes) => nodes.map((n) => n.getBoundingClientRect().width));
        note(
            `phone ${width}x${height}: dock item widths ${dock.map((w) => w.toFixed(2)).join(', ')}`,
        );
        expect(dock).toHaveLength(4);
        expect(spread(dock)).toBeLessThanOrEqual(1);

        const scroll = await sideScroll(page);
        note(`phone ${width}x${height}: sideways scroll ${scroll} px`);
        expect(scroll).toBeLessThanOrEqual(0);

        // The badge: the symbol block is the screen less the two 16 px
        // gutters (capped at 60dvh, which neither size reaches). The quiet
        // zone of four modules is inside it, so the dark modules span 21/29
        // of it on a version-1 code.
        await page.getByRole('button', { name: 'Мій бейдж' }).click();
        const symbol = page.getByTestId('badge-symbol');
        await expect(symbol.locator('svg')).toBeVisible();
        await settled(page);
        const box = await symbol.evaluate((n) => ({
            width: n.getBoundingClientRect().width,
            inner: window.innerWidth,
            cap: window.innerHeight * 0.6,
        }));
        const expected = Math.min(box.inner - 32, box.cap);
        note(
            `phone ${width}x${height}: badge symbol ${box.width.toFixed(2)} px of ${box.inner} (expected ${expected.toFixed(2)})`,
        );
        expect(Math.abs(box.width - expected)).toBeLessThanOrEqual(1);
        await page.context().close();
    });
}

for (const [width, height] of [
    [1280, 800],
    [1440, 900],
] as const) {
    test(`the attendance screen lines up at ${width}×${height}`, async ({ browser }) => {
        const seed = readSeed();
        const page = await deskAt(browser, seed.people.admin.cookie, width, height);
        await page.goto('/foreman-dashboard');
        const rows = page.locator('[data-row]');
        await expect(rows.first()).toBeVisible();
        const count = await rows.count();
        note(`attendance ${width}x${height}: ${count} rows`);
        expect(count).toBeGreaterThan(1);

        const measures = await rows.evaluateAll((nodes) =>
            nodes.map((n) => {
                const box = (selector: string) => {
                    const el = n.querySelector(selector);
                    if (!el) throw new Error(`a row without ${selector}`);
                    return el.getBoundingClientRect();
                };
                const hours = n.querySelector('[data-hours] input');
                const minutes = n.querySelector('[data-hours] select');
                return {
                    chipRight: box('[data-chip]').right,
                    hoursLeft: box('[data-hours]').left,
                    nameLeft: box('[data-name]').left,
                    height: n.getBoundingClientRect().height,
                    boxes:
                        hours && minutes
                            ? [
                                  hours.getBoundingClientRect().width,
                                  minutes.getBoundingClientRect().width,
                              ]
                            : null,
                };
            }),
        );
        // The chip's right edge is the hours field's left edge minus the gap:
        // the hours are a fixed width, so one left edge means one chip edge.
        const hoursLeft = spread(measures.map((m) => m.hoursLeft));
        const nameLeft = spread(measures.map((m) => m.nameLeft));
        const chipRight = spread(measures.map((m) => m.chipRight));
        note(`attendance ${width}x${height}: hours left edges spread ${hoursLeft.toFixed(2)} px`);
        note(`attendance ${width}x${height}: name left edges spread ${nameLeft.toFixed(2)} px`);
        note(`attendance ${width}x${height}: chip right edges spread ${chipRight.toFixed(2)} px`);
        note(
            `attendance ${width}x${height}: row heights ${[...new Set(measures.map((m) => Math.round(m.height)))].join(', ')} px`,
        );
        expect(hoursLeft).toBeLessThanOrEqual(1);
        expect(nameLeft).toBeLessThanOrEqual(1);
        expect(chipRight).toBeLessThanOrEqual(1);
        for (const m of measures) expect(m.height).toBeGreaterThanOrEqual(56);

        // The hours and the minutes: two boxes of one width.
        const pairs = measures.flatMap((m) => (m.boxes ? [m.boxes] : []));
        expect(pairs.length).toBeGreaterThan(0);
        const boxSpread = Math.max(...pairs.map(([a = 0, b = 0]) => Math.abs(a - b)));
        note(
            `attendance ${width}x${height}: hours box ${pairs[0]?.[0]?.toFixed(2)} px, minutes box ${pairs[0]?.[1]?.toFixed(2)} px, widest difference ${boxSpread.toFixed(2)} px`,
        );
        expect(boxSpread).toBeLessThanOrEqual(1);

        // The seeded welder's day under the name.
        const welder = rows.filter({ hasText: FORECAST_ROW });
        await expect(welder).toContainText('сьогодні зварено 6 шт');
        const forecast = welder.locator('[data-forecast]');
        await expect(forecast).toContainText('за темпом норма о');
        note(
            `attendance ${width}x${height}: forecast row «${(await forecast.innerText()).replace(/\s+/g, ' ')}»`,
        );

        // One tick raises the bar, inside the window and over the list.
        await page
            .getByRole('checkbox', { name: /^Вибрати: / })
            .first()
            .check({ force: true });
        const bar = page.getByRole('region', { name: 'Вибрані люди' });
        await expect(bar).toBeVisible();
        await expect(bar).toContainText('1 вибрано · ще не збережено');
        const barBox = await bar.evaluate((n) => {
            const r = n.getBoundingClientRect();
            return { top: r.top, bottom: r.bottom, inner: window.innerHeight };
        });
        note(
            `attendance ${width}x${height}: selection bar ${barBox.top.toFixed(0)}–${barBox.bottom.toFixed(0)} px of ${barBox.inner}`,
        );
        expect(barBox.top).toBeGreaterThanOrEqual(0);
        expect(barBox.bottom).toBeLessThanOrEqual(barBox.inner);
        await page.context().close();
    });
}

test('the attendance screen fits a phone at 360×800', async ({ browser }) => {
    const seed = readSeed();
    const context = await browser.newContext({
        ...devices['Pixel 7'],
        ...CONTEXT,
        viewport: { width: 360, height: 800 },
    });
    await signIn(context, seed.people.admin.cookie);
    const page = await context.newPage();
    await page.goto('/foreman-dashboard');
    await expect(page.locator('[data-row]').first()).toBeVisible();

    const scroll = await sideScroll(page);
    note(`attendance 360x800: sideways scroll ${scroll} px`);
    expect(scroll).toBeLessThanOrEqual(0);

    const outside = await page
        .locator('[data-row] [data-hours]')
        .evaluateAll(
            (nodes) =>
                nodes.filter((n) => n.getBoundingClientRect().right > window.innerWidth).length,
        );
    note(`attendance 360x800: hours fields past the right edge ${outside}`);
    expect(outside).toBe(0);
    await context.close();
});

/**
 * The after pictures for the report, only when `E2E_SHOTS_DIR` names a
 * folder: the phone's first screen and the badge at 390×844, and «Явка» at
 * 1440×900 as a list, with two people ticked, and with the popup open —
 * each taken once its transitions have ended.
 */
test('the after pictures', async ({ browser }) => {
    const dir = process.env.E2E_SHOTS_DIR;
    test.skip(!dir, 'E2E_SHOTS_DIR is not set');
    if (!dir) return;
    mkdirSync(dir, { recursive: true });
    const seed = readSeed();

    const phonePage = await phoneAt(browser, seed.people.forecast.cookie, 390, 844);
    await phonePage.goto('/cabinet');
    await expect(phonePage.locator('[data-norm-line]')).toBeVisible();
    await expect(phonePage.locator('[data-card="pay"] [data-hero]')).toBeVisible();
    await settled(phonePage);
    // The screen as the phone shows it, the dock over the cards: a full-page
    // capture paints the fixed dock mid-page.
    await phonePage.screenshot({ path: `${dir}/S3b-phone-today.png` });
    await phonePage.getByRole('button', { name: 'Мій бейдж' }).click();
    await expect(phonePage.getByTestId('badge-symbol').locator('svg')).toBeVisible();
    await settled(phonePage);
    await phonePage.screenshot({ path: `${dir}/S3c-phone-badge.png` });
    await phonePage.context().close();

    const deskPage = await deskAt(browser, seed.people.admin.cookie, 1440, 900);
    await deskPage.goto('/foreman-dashboard');
    await expect(deskPage.locator('[data-row]').first()).toBeVisible();
    await expect(deskPage.locator('[data-forecast]').first()).toBeVisible();
    await settled(deskPage);
    await deskPage.screenshot({ path: `${dir}/S4-attendance-list.png` });
    const boxes = deskPage.getByRole('checkbox', { name: /^Вибрати: / });
    await boxes.nth(0).check({ force: true });
    await boxes.nth(1).check({ force: true });
    await expect(deskPage.getByRole('region', { name: 'Вибрані люди' })).toBeVisible();
    // The pointer off the rows: a hovered checkbox is not what the screen shows.
    await deskPage.mouse.move(0, 0);
    await settled(deskPage);
    await deskPage.screenshot({ path: `${dir}/S4-attendance-select.png` });
    await deskPage.getByRole('button', { name: /^Змінити явку / }).click();
    const popup = deskPage.getByRole('dialog');
    await expect(popup).toBeVisible();
    await settled(deskPage);
    // Nothing between the popup and the page is still fading.
    const opacity = await popup.evaluate((n) => {
        let el: Element | null = n;
        let o = 1;
        while (el) {
            o *= parseFloat(getComputedStyle(el).opacity);
            el = el.parentElement;
        }
        return o;
    });
    expect(opacity).toBe(1);
    await deskPage.screenshot({ path: `${dir}/S4-attendance-popup.png` });
    await deskPage.context().close();
});
