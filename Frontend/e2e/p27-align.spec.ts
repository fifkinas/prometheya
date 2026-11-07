import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';

import { devices, expect, test, type Browser, type Page } from '@playwright/test';

import { readSeed, signIn } from './fixtures.ts';
import { BASE_URL } from './stack.ts';

/**
 * «Р-27» pass 2: the alignment the approved pictures promise, measured in a
 * real browser rather than read off a screenshot.
 *
 * The phone at 360×800 and 390×844: the three cards share both edges to a
 * pixel, the hero figures are tabular, the four dock items are one width,
 * nothing scrolls sideways, and the norm's main line stays on one line. The
 * attendance screen at 1280×800 and 1440×900: every state chip ends on one
 * right edge, every hours field starts on one left edge, every name starts
 * on one left edge; at 360×800 nothing scrolls sideways and the hours stay
 * on screen.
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

/** How far the page scrolls sideways: zero is the only right answer. */
const sideScroll = (page: Page) =>
    page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

const spread = (values: number[]) => Math.max(...values) - Math.min(...values);

for (const [width, height] of [
    [360, 800],
    [390, 844],
] as const) {
    test(`the phone cabinet lines up at ${width}×${height}`, async ({ browser }) => {
        const seed = readSeed();
        const page = await phoneAt(browser, seed.people.welder.cookie, width, height);
        await page.goto('/cabinet');
        await expect(page.getByRole('tab', { name: 'Сьогодні' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
        await expect(page.locator('[data-card="pay"] [data-hero]')).toBeVisible();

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

        // The norm's main line, when the day has one: one line high.
        const normLine = page.locator('[data-norm-line]');
        if ((await normLine.count()) > 0) {
            const lines = await normLine.evaluate((n) => {
                const lh = parseFloat(getComputedStyle(n).lineHeight);
                return Math.round(n.getBoundingClientRect().height / lh);
            });
            note(`phone ${width}x${height}: «До норми» line count ${lines}`);
            expect(lines).toBe(1);
        } else {
            note(
                `phone ${width}x${height}: «До норми» line not drawn (no scans for the seed today)`,
            );
        }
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
                return {
                    chipRight: box('[data-chip]').right,
                    hoursLeft: box('[data-hours]').left,
                    nameLeft: box('[data-name]').left,
                    height: n.getBoundingClientRect().height,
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
 * 1440×900 as a list, with two people ticked, and with the popup open.
 */
test('the after pictures', async ({ browser }) => {
    const dir = process.env.E2E_SHOTS_DIR;
    test.skip(!dir, 'E2E_SHOTS_DIR is not set');
    if (!dir) return;
    mkdirSync(dir, { recursive: true });
    const seed = readSeed();

    const phonePage = await phoneAt(browser, seed.people.welder.cookie, 390, 844);
    await phonePage.goto('/cabinet');
    await expect(phonePage.locator('[data-card="pay"] [data-hero]')).toBeVisible();
    await phonePage.screenshot({ path: `${dir}/S3b-phone-today.png`, fullPage: true });
    await phonePage.getByRole('button', { name: 'Мій бейдж' }).click();
    await expect(phonePage.getByTestId('badge-symbol')).toBeVisible();
    await phonePage.screenshot({ path: `${dir}/S3c-phone-badge.png` });
    await phonePage.context().close();

    const deskPage = await deskAt(browser, seed.people.admin.cookie, 1440, 900);
    await deskPage.goto('/foreman-dashboard');
    await expect(deskPage.locator('[data-row]').first()).toBeVisible();
    await deskPage.screenshot({ path: `${dir}/S4-attendance-list.png` });
    const boxes = deskPage.getByRole('checkbox', { name: /^Вибрати: / });
    await boxes.nth(0).check({ force: true });
    await boxes.nth(1).check({ force: true });
    await deskPage.screenshot({ path: `${dir}/S4-attendance-select.png` });
    await deskPage.getByRole('button', { name: /^Змінити явку / }).click();
    await expect(deskPage.getByRole('dialog')).toBeVisible();
    await deskPage.screenshot({ path: `${dir}/S4-attendance-popup.png` });
    await deskPage.context().close();
});
