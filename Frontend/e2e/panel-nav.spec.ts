import { expect, test, type Page } from '@playwright/test';

import { desk, loginAsDirector, readSeed } from './fixtures.ts';

/**
 * «Р-27e»: a section switch in «Панель» never blanks the page.
 *
 * The owner, 11.11.2026: every click on a section showed a black screen for
 * a moment and a «page refresh», and clicking the section already open showed
 * it again. The cause was the sidebar's links: each named `/panel/<section>`,
 * an address the panel only ever redirects, and the panel answered a redirect
 * by rendering `<Navigate>` in place of its whole shell — the sidebar, the bar
 * and the item unmounted for one commit and mounted again after it.
 *
 * Measured, not eyeballed, on the real stack as the director at 1440×900:
 *
 * - a marker put on `window` after the first load survives every click — a
 *   full document load would lose it;
 * - `performance.getEntriesByType('navigation')` stays at one entry;
 * - a `MutationObserver`, installed before the app's first script, records
 *   every moment the shell leaves the DOM, the app-level route fallback or
 *   the panel's full-screen loader enters it, or the content area's own
 *   skeleton appears;
 * - clicking the open section and the open item writes nothing to the
 *   history and replaces nothing on screen.
 */

/** Installed in every document before the app runs; see the file's comment. */
function watchTheShell(): void {
    interface Seen {
        what: string;
        at: number;
    }
    const w = window as unknown as {
        __r27eSeen: Seen[];
        __r27eHistory: string[];
    };
    w.__r27eSeen = [];
    w.__r27eHistory = [];
    const note = (what: string) => w.__r27eSeen.push({ what, at: Math.round(performance.now()) });

    for (const method of ['pushState', 'replaceState'] as const) {
        const original = history[method].bind(history);
        history[method] = (data: unknown, unused: string, url?: string | URL | null) => {
            w.__r27eHistory.push(`${method} ${String(url ?? '')}`);
            original(data, unused, url);
        };
    }

    const has = (node: Element, selector: string) =>
        node.matches(selector) || node.querySelector(selector) !== null;
    new MutationObserver((records) => {
        for (const record of records) {
            for (const node of record.addedNodes) {
                if (!(node instanceof Element)) continue;
                // The app-level fallback: the test id, or its bare shape on a
                // tree built before the id was given.
                if (
                    has(node, '[data-testid="route-fallback"]') ||
                    node.matches('main > div.min-h-screen.bg-canvas:empty')
                ) {
                    note('route-fallback');
                }
                if ((node.textContent ?? '').includes('Завантажуємо панель')) {
                    note('full-screen-loader');
                }
                if (has(node, '[data-testid="panel-content-loading"]')) note('content-skeleton');
            }
            for (const node of record.removedNodes) {
                if (node instanceof Element && has(node, '[data-testid="panel-nav"]')) {
                    note('shell-unmounted');
                }
            }
        }
    }).observe(document, { childList: true, subtree: true });
}

interface Reading {
    marker: unknown;
    navigations: number;
    seen: { what: string; at: number }[];
    history: string[];
    shellKept: boolean;
    headingKept: boolean;
}

/** What the page has recorded since the marks were put down. */
async function read(page: Page): Promise<Reading> {
    return page.evaluate(() => {
        const w = window as unknown as {
            __r27e?: number;
            __r27eSeen?: { what: string; at: number }[];
            __r27eHistory?: string[];
        };
        // A mark is an attribute React does not manage: a node drawn anew
        // comes without it.
        const nav = document.querySelector('[data-testid="panel-nav"]');
        const heading = document.querySelector('[data-testid="panel"] h1');
        return {
            marker: w.__r27e,
            navigations: performance.getEntriesByType('navigation').length,
            seen: w.__r27eSeen ?? [],
            history: w.__r27eHistory ?? [],
            shellKept: nav?.getAttribute('data-r27e-mark') === '1',
            headingKept: heading?.getAttribute('data-r27e-mark') === '1',
        };
    });
}

/** Put the marks down: the window, the sidebar's node, the heading's node, empty logs. */
async function mark(page: Page): Promise<void> {
    await page.evaluate(() => {
        const w = window as unknown as {
            __r27e: number;
            __r27eSeen: unknown[];
            __r27eHistory: unknown[];
        };
        w.__r27e = 1;
        w.__r27eSeen = [];
        w.__r27eHistory = [];
        document.querySelector('[data-testid="panel-nav"]')?.setAttribute('data-r27e-mark', '1');
        document.querySelector('[data-testid="panel"] h1')?.setAttribute('data-r27e-mark', '1');
    });
}

/** The home door's check, whose 401 without a home cookie is its designed answer. */
const HOME_CHECK = '/api/v1/home/check';

const FIVE = ['Люди', 'Виробництво', 'Якість', 'Склад', 'Система'] as const;

test('a section switch keeps the shell on screen, and a click on the open one does nothing', async ({
    browser,
}) => {
    const seed = readSeed();
    const page = await desk(browser);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.addInitScript(watchTheShell);
    const errors: string[] = [];
    page.on('console', (message) => {
        if (message.type() !== 'error') return;
        // Sign-in page asks the home door («СК-45»); with no home cookie 401 is its designed answer.
        if (message.location().url.endsWith(HOME_CHECK) && message.text().includes('401')) return;
        errors.push(message.text());
    });
    page.on('pageerror', (error) => errors.push(String(error)));

    await loginAsDirector(page, seed);
    await page.goto('/panel');
    await expect(page.getByRole('heading', { level: 1, name: 'Огляд' })).toBeVisible();
    await mark(page);

    const sections = page.getByRole('navigation', { name: 'Розділи панелі' });
    const link = (name: string) => sections.getByRole('link', { name: new RegExp(`^${name}`) });

    // Five sections, each twice: there and back through all five, two rounds.
    for (let round = 0; round < 2; round += 1) {
        for (const name of FIVE) {
            await link(name).click();
            await expect(page.getByRole('heading', { level: 1, name })).toBeVisible();
            await expect(link(name)).toHaveAttribute('aria-current', 'page');
        }
    }
    const switches = await read(page);
    test.info().annotations.push({
        type: 'switches',
        description: JSON.stringify(switches),
    });

    // The open section three times, then the open item's tab three times.
    await mark(page);
    for (let i = 0; i < 3; i += 1) {
        await link('Система').click();
        await page.waitForTimeout(150);
    }
    const tabs = page.getByRole('tablist', { name: 'Розділ «Система»' });
    const openTab = tabs.getByRole('tab', { selected: true });
    for (let i = 0; i < 3; i += 1) {
        await openTab.click();
        await page.waitForTimeout(150);
    }
    const repeats = await read(page);
    test.info().annotations.push({ type: 'repeats', description: JSON.stringify(repeats) });
    // The readings in the run's output: the numbers a report quotes.
    process.stdout.write(`[r27e] switches ${JSON.stringify(switches)}
`);
    process.stdout.write(`[r27e] repeats ${JSON.stringify(repeats)}
`);
    process.stdout.write(`[r27e] console errors ${JSON.stringify(errors)}
`);

    // The document was never reloaded.
    expect(switches.marker).toBe(1);
    expect(switches.navigations).toBe(1);
    expect(repeats.marker).toBe(1);
    expect(repeats.navigations).toBe(1);
    // The shell never left the page and nothing full-screen covered it.
    const blanks = (reading: Reading) =>
        reading.seen.filter((entry) => entry.what !== 'content-skeleton');
    expect(blanks(switches)).toEqual([]);
    expect(switches.shellKept).toBe(true);
    // A click on what is already open: no history entry, no skeleton, the
    // same nodes on screen.
    expect(repeats.seen).toEqual([]);
    expect(repeats.history).toEqual([]);
    expect(repeats.shellKept).toBe(true);
    expect(repeats.headingKept).toBe(true);
    expect(errors).toEqual([]);
});
