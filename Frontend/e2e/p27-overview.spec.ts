import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test, type Page } from '@playwright/test';

import * as fx from '../src/features/panel-overview/overviewFixtures.ts';

/**
 * «Р-27», pass 3b: «Огляд» on one screen (S5) and «Хто де сидить» (S7),
 * measured in a real browser against the fit stack — no backend: every
 * `/api/` request is answered here from `overviewFixtures.ts`, the socket is
 * played with no answers.
 *
 * `P27_3B_MODE=before` photographs today's «Огляд» (run on the commit before
 * the pass); the default photographs and measures the new screens. Shots and
 * numbers go to `P27_3B_OUT` (`e2e/.output/p27-overview` without it).
 *
 * The approved picture was drawn on Friday 06.11.2026 at 12:40, so the
 * browser's clock is held there and the fixtures are written for that day.
 */

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = process.env.P27_3B_OUT?.trim() || path.join(HERE, '.output', 'p27-overview');
const MODE = process.env.P27_3B_MODE === 'before' ? 'before' : 'after';
const SHOTS = path.join(OUT, MODE);
mkdirSync(SHOTS, { recursive: true });
const FIT = path.join(OUT, MODE === 'before' ? 'fit-before.txt' : 'fit.txt');
writeFileSync(FIT, '');
const note = (line: string) => appendFileSync(FIT, `${line}\n`);
// One worker for this file: each worker that loads it would empty fit.txt again.
test.describe.configure({ mode: 'serial' });

const DAY = '2026-11-06';
const NOW = new Date('2026-11-06T10:40:00Z'); // 12:40 in Kyiv

const PERMISSIONS = [
    'access_control_panel',
    'view_all_logs',
    'view_action_logs',
    'view_production',
    'manage_production',
    'manage_orders',
    'manage_system',
    'manage_posts',
    'view_warehouse',
    'export_salary',
    'register_workers',
    'override_attendance',
    'assign_roles',
];

const SESSION = {
    status: 'success',
    worker_id: '1001',
    worker_pk: fx.VIEWER_ID,
    full_name: 'Гончар Світлана Петрівна',
    role: 'super_admin',
    role_label: 'Директор',
    rank: 6,
    permissions: PERMISSIONS,
    sections: null,
    landing: 'control_panel',
    ui_settings: { show_employment_tint: true, show_present: true, show_absent: true },
    seen_changes_at: '2026-11-08T00:00:00+02:00',
    version: '1.02.20',
};

const envelope = (data: unknown) => ({ status: 'success', data });

interface Options {
    door?: 'live' | 'empty';
}

/** Every route the panel reads; anything else answers an empty list and is noted. */
async function mockPanel(page: Page, options: Options = {}): Promise<string[]> {
    const unanswered: string[] = [];
    const routes: Record<string, () => unknown> = {
        '/api/v1/foreman/check-session': () => SESSION,
        '/api/v1/director/shifts/live': () => envelope(fx.liveShifts()),
        '/api/v1/director/shifts/live-attendance': () => ({
            status: 'success',
            is_empty: false,
            data: fx.liveAttendance(DAY),
        }),
        '/api/v1/director/analytics/prints': () => ({
            status: 'success',
            global_trends: { today: 412, last_3_days: 1180, last_7_days: 2650 },
            worker_totals: {},
            print_matrix: [],
        }),
        '/api/v1/director/analytics/phases': () =>
            envelope([
                { name: 'Зварювання', Кількість: 190 },
                { name: 'Паяння', Кількість: 170 },
            ]),
        '/api/v1/admin/leaderboard': () => envelope(fx.staff()),
        '/api/v1/production/hall': () => envelope(fx.hall()),
        '/api/v1/production/workplaces': () => envelope(fx.workplaces(DAY)),
        '/api/v1/personnel/board': () => envelope(fx.board(DAY)),
        '/api/v1/hik/events/day': () =>
            envelope(options.door === 'empty' ? fx.doorDayEmpty(DAY) : fx.doorDay(DAY)),
        '/api/v1/director/production-today': () => envelope(fx.productionToday()),
        '/api/v1/director/quality-today': () => envelope(fx.qualityToday()),
        '/api/v1/orders': () => envelope(fx.orders()),
        '/api/v1/changes': () => ({ status: 'success', ...fx.changes() }),
        '/api/v1/director/action-logs': () => envelope(fx.actionLogs(DAY)),
        '/api/v1/auth/profile/attendance': () => ({
            status: 'success',
            attendance: {
                date: DAY,
                allowed: true,
                marked: true,
                is_present: true,
                hours: 9,
                minutes: 0,
                absence_reason: null,
                locked: false,
                marked_at: `${DAY}T08:02:00+02:00`,
                shift_status: 'closed',
            },
        }),
    };
    await page.route(
        (url) => url.pathname.startsWith('/api/'),
        async (route) => {
            const request = route.request();
            const { pathname } = new URL(request.url());
            const answer = request.method() === 'GET' ? routes[pathname] : undefined;
            if (answer) {
                await route.fulfill({ status: 200, json: answer() });
                return;
            }
            unanswered.push(`${request.method()} ${pathname}`);
            await route.fulfill({ status: 200, json: envelope([]) });
        },
    );
    await page.routeWebSocket(
        (url) => url.pathname === '/ws',
        () => undefined,
    );
    return unanswered;
}

async function openPanel(
    page: Page,
    size: { width: number; height: number },
    theme: 'light' | 'dark',
    options: Options = {},
): Promise<string[]> {
    await page.setViewportSize(size);
    await page.clock.setFixedTime(NOW);
    await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
    await page.addInitScript((choice) => {
        try {
            window.localStorage.setItem('prometheya-theme', choice);
            window.localStorage.removeItem('director_active_tab');
        } catch {
            // A page without storage still follows the emulated scheme.
        }
    }, theme);
    const unanswered = await mockPanel(page, options);
    page.on('pageerror', (error) => note(`  page error: ${error.message}`));
    await page.goto('/control-panel');
    // The first case compiles the panel's chunk on the dev server. Since the
    // ten sections («Р-27d») the overview's first tab is «Сьогодні».
    await expect(page.getByRole('tab', { name: 'Сьогодні', exact: true }).first()).toBeVisible({
        timeout: 80_000,
    });
    return unanswered;
}

const name = (screen: string, w: number, h: number) => `${screen}-${String(w)}x${String(h)}`;

/**
 * Waits out the shell's entrance (`animate-rise`, `animate-fade-in`): while
 * it runs every box sits 20–40 px low, and a measure taken then reads a fold
 * the settled page does not have. Endless animations are not waited for.
 */
async function settle(page: Page) {
    await page.waitForFunction(() =>
        document
            .getAnimations()
            .every(
                (a) => a.playState !== 'running' || a.effect?.getTiming().iterations === Infinity,
            ),
    );
    // One more frame for the re-measure the end of the entrance asks for.
    await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => done(null))));
}

async function measure(page: Page) {
    await settle(page);
    return page.evaluate(() => {
        // What stands under the screen's bottom edge: each ancestor's bottom
        // and bottom padding, so a fold that is crossed says by what.
        const chain: string[] = [];
        let el = document.querySelector<HTMLElement>(
            '[data-testid="overview-today"], [data-testid="who-sits-where"]',
        );
        while (el && el !== document.body) {
            const r = el.getBoundingClientRect();
            const pb = getComputedStyle(el).paddingBottom;
            const below = [...(el.parentElement?.children ?? [])]
                .filter((s) => s !== el && s.getBoundingClientRect().top >= r.bottom - 1)
                .map(
                    (s) =>
                        `${s.tagName.toLowerCase()}.${(s.getAttribute('class') ?? '').split(' ').slice(0, 3).join('.')}=${String(Math.round(s.getBoundingClientRect().height))}`,
                );
            chain.push(
                `${el.tagName.toLowerCase()}:${String(Math.round(r.bottom))}/${pb}${below.length ? ` [${below.join(', ')}]` : ''}`,
            );
            el = el.parentElement;
        }
        return {
            doc: document.documentElement.scrollHeight,
            view: window.innerHeight,
            wide: document.documentElement.scrollWidth,
            width: window.innerWidth,
            chain: chain.join(' < '),
        };
    });
}

if (MODE === 'before') {
    for (const size of [
        { width: 1440, height: 900 },
        { width: 1280, height: 800 },
    ]) {
        test(`before: «Огляд» at ${String(size.width)}×${String(size.height)}`, async ({
            page,
        }) => {
            const unanswered = await openPanel(page, size, 'light');
            await expect(page.getByText('Персонал та явка')).toBeVisible();
            const m = await measure(page);
            note(
                `before ${name('overview', size.width, size.height)}: document ${String(m.doc)} px for a ${String(m.view)} px window; unanswered ${unanswered.join(', ') || 'none'}`,
            );
            await page.screenshot({
                path: path.join(SHOTS, `${name('overview', size.width, size.height)}.png`),
            });
        });
    }
} else {
    const ONE_SCREEN = [
        { width: 1440, height: 900 },
        { width: 1280, height: 800 },
        { width: 1024, height: 768 },
    ];

    for (const size of ONE_SCREEN) {
        test(`«Огляд» is one screen at ${String(size.width)}×${String(size.height)}`, async ({
            page,
        }) => {
            const unanswered = await openPanel(page, size, 'light');
            const overview = page.getByTestId('overview-today');
            await expect(overview).toBeVisible();
            await expect(overview.getByText('214')).toBeVisible();
            await expect(overview.getByText('Бондар Василь Іванович')).toBeVisible();
            const m = await measure(page);
            // The edges of the cards: the strip and the two rows share both edges.
            const edges = await page.evaluate(() =>
                [...document.querySelectorAll('[data-testid="overview-today"] [data-card]')].map(
                    (el) => {
                        const r = el.getBoundingClientRect();
                        return {
                            card: el.getAttribute('data-card'),
                            left: Math.round(r.left),
                            right: Math.round(r.right),
                            top: Math.round(r.top),
                            bottom: Math.round(r.bottom),
                        };
                    },
                ),
            );
            const lefts = new Set(
                edges.filter((e) => e.card !== 'people' && e.card !== 'changes').map((e) => e.left),
            );
            const rights = new Set(
                edges
                    .filter((e) => e.card !== 'foremen' && e.card !== 'orders')
                    .map((e) => e.right),
            );
            const lowest = Math.max(...edges.map((e) => e.bottom));
            note(
                `${name('overview', size.width, size.height)}: document ${String(m.doc)} px for a ${String(m.view)} px window (fold ${m.doc <= m.view ? 'not crossed' : 'CROSSED'}); lowest card edge ${String(lowest)}; left edges ${[...lefts].join('/')}; right edges ${[...rights].join('/')}; sideways ${String(m.wide)}/${String(m.width)}`,
            );
            for (const e of edges) {
                note(
                    `  ${e.card ?? '?'}: ${String(e.left)}-${String(e.right)} × ${String(e.top)}-${String(e.bottom)}`,
                );
            }
            // A card's list may scroll inside it only where the brief allows it
            // («Нововведення»); the foremen's rows read whole at every width.
            const foremen = await page.evaluate(() => {
                const list = document.querySelector('[data-card="foremen"] ul');
                return list ? { scroll: list.scrollHeight, client: list.clientHeight } : null;
            });
            note(`  unanswered: ${unanswered.join(', ') || 'none'}`);
            note(`  bottoms (box < parents, px/padding): ${m.chain}`);
            note(
                `  foremen rows ${String(foremen?.scroll)} px in ${String(foremen?.client)} px; changes: whole list, «ще N» hidden`,
            );
            // «Р-27l» (E3): one screen from 768 px of height. Below 800 px the
            // cards still grow rather than slice a chip or an order («Р-27f»);
            // the section title giving way below 780 px (E1) pays for it.
            if (size.height >= 768) {
                expect(m.doc, 'the overview scrolls').toBeLessThanOrEqual(m.view);
            }
            // E1: the title is the page's one h1 at every size; below 780 px of
            // height it is visually hidden, never removed.
            const title = page.getByRole('heading', { level: 1, name: 'Огляд' });
            await expect(title).toHaveCount(1);
            const titleBox = await title.boundingBox();
            note(
                `  title: ${titleBox ? `${String(Math.round(titleBox.width))}×${String(Math.round(titleBox.height))} at y ${String(Math.round(titleBox.y))}` : 'no box'}`,
            );
            if (size.height < 780) {
                expect(titleBox?.height ?? 0, 'the title is drawn').toBeLessThanOrEqual(1);
            } else {
                expect(titleBox?.height ?? 0, 'the title is not drawn').toBeGreaterThan(20);
            }
            const sliced = await page.evaluate(() =>
                ['people', 'orders']
                    .map((card) => document.querySelector(`[data-card="${card}"]`))
                    .filter(
                        (el): el is Element => el !== null && el.scrollHeight > el.clientHeight + 1,
                    )
                    .map((el) => el.getAttribute('data-card')),
            );
            expect(sliced, 'a card slices its content').toEqual([]);
            expect(foremen && foremen.scroll <= foremen.client + 1, 'foremen rows clipped').toBe(
                true,
            );
            await expect(overview.locator('[data-card="changes"] li')).toHaveCount(7);
            await expect(overview.getByText(/^ще \d+$/)).toBeHidden();
            expect(m.wide).toBeLessThanOrEqual(m.width);
            expect(lefts.size, 'cards share the left edge').toBe(1);
            expect(rights.size, 'cards share the right edge').toBe(1);
            await page.screenshot({
                path: path.join(SHOTS, `${name('overview', size.width, size.height)}.png`),
            });
        });
    }

    test('«Огляд» on a phone, 390×844: stacked, three changes and «ще N»', async ({ page }) => {
        await openPanel(page, { width: 390, height: 844 }, 'light');
        const overview = page.getByTestId('overview-today');
        await expect(overview).toBeVisible();
        await expect(overview.getByText('ще 4')).toBeVisible();
        const m = await measure(page);
        // The hall line's three counts: one row, a column each.
        const counts = await page.evaluate(() => {
            const grid = document.querySelector('[data-testid="hall-line"] .grid');
            return grid
                ? [...grid.children].map((c) => Math.round(c.getBoundingClientRect().top))
                : [];
        });
        note(
            `${name('overview', 390, 844)}: document ${String(m.doc)} px, sideways ${String(m.wide)}/${String(m.width)}; hall counts at tops ${counts.join('/')}`,
        );
        expect(m.wide).toBeLessThanOrEqual(m.width);
        expect(counts).toHaveLength(3);
        expect(new Set(counts).size, 'the hall counts wrap').toBe(1);
        await page.screenshot({
            path: path.join(SHOTS, `${name('overview', 390, 844)}.png`),
            fullPage: true,
        });
    });

    test('«Огляд» in the dark theme, 1440×900', async ({ page }) => {
        await openPanel(page, { width: 1440, height: 900 }, 'dark');
        await expect(page.getByTestId('overview-today').getByText('214')).toBeVisible();
        const m = await measure(page);
        expect(m.doc).toBeLessThanOrEqual(m.view);
        await page.screenshot({ path: path.join(SHOTS, 'overview-dark-1440x900.png') });
    });

    for (const size of [
        { width: 1440, height: 900 },
        { width: 1280, height: 800 },
    ]) {
        test(`«Хто де сидить» at ${String(size.width)}×${String(size.height)}`, async ({
            page,
        }) => {
            const unanswered = await openPanel(page, size, 'light');
            await page.getByRole('tab', { name: 'Зал', exact: true }).click();
            const hall = page.getByTestId('who-sits-where');
            await expect(hall.getByText('Савчук А.')).toBeVisible();
            const figures = hall.getByTestId('hall-figures');
            await expect(figures).toBeVisible();
            await settle(page);
            const box = await page.evaluate(() => {
                const rect = (sel: string) => {
                    const el = document.querySelector(sel);
                    if (!el) return null;
                    const r = el.getBoundingClientRect();
                    return {
                        top: Math.round(r.top),
                        bottom: Math.round(r.bottom),
                        height: Math.round(r.height),
                    };
                };
                const fits = (sel: string) => {
                    const el = document.querySelector(sel);
                    return el ? el.scrollHeight <= el.clientHeight + 1 : null;
                };
                const entrance = rect('[data-testid="hall-entrance"]');
                const figs = document.querySelector('[data-testid="hall-figures"]');
                const lines = figs
                    ? new Set(
                          [...figs.children].map((c) => Math.round(c.getBoundingClientRect().top)),
                      ).size
                    : 0;
                return {
                    cards: rect('[data-testid="zone-cards"]'),
                    plan: rect('[data-testid="hall-plan"]'),
                    entrance,
                    cardsFit: fits('[data-testid="zone-cards"]'),
                    expectedFit: fits('[aria-label="Очікуються, ще не сіли"] > div:last-child'),
                    // The events show the newest rows that fit whole; a row that
                    // does not is hidden, never cut in half.
                    eventsFit: (() => {
                        const list = document.querySelector('[aria-label="Останні події"] ul');
                        if (!list) return null;
                        const bottom = list.getBoundingClientRect().bottom + 1;
                        const shown = [...list.children].filter(
                            (row) => getComputedStyle(row).visibility !== 'hidden',
                        );
                        return (
                            shown.length > 0 &&
                            shown.every((row) => row.getBoundingClientRect().bottom <= bottom)
                        );
                    })(),
                    lines,
                    view: window.innerHeight,
                };
            });
            note(
                `${name('hall', size.width, size.height)}: zone cards ${JSON.stringify(box.cards)}, plan ${JSON.stringify(box.plan)}, entrance ${JSON.stringify(box.entrance)}, window ${String(box.view)}; header figures on ${String(box.lines)} line(s); whole without scrolling: zones ${String(box.cardsFit)}, expected ${String(box.expectedFit)}, events ${String(box.eventsFit)}; unanswered ${unanswered.join(', ') || 'none'}`,
            );
            expect(box.lines).toBe(1);
            expect(box.cardsFit, 'zone cards clipped').toBe(true);
            expect(box.expectedFit, '«Очікуються» clipped').toBe(true);
            expect(box.eventsFit, '«Останні події» clipped').toBe(true);
            // The plan is a plan, not a thumbnail: it ends inside the window and
            // is at least 260 px tall, with the entrance named inside it.
            expect(box.plan && box.plan.bottom <= box.view && box.plan.height >= 260).toBe(true);
            await expect(hall.getByTestId('hall-entrance')).toHaveText('вхід · прохідна');
            expect(
                box.entrance &&
                    box.plan &&
                    box.entrance.top >= box.plan.top &&
                    box.entrance.bottom <= box.plan.bottom,
            ).toBe(true);
            await page.screenshot({
                path: path.join(SHOTS, `${name('hall', size.width, size.height)}.png`),
            });
        });
    }

    test('«Хто де сидить» with the door silent: «Прохідна не підключена»', async ({ page }) => {
        await openPanel(page, { width: 1440, height: 900 }, 'light', { door: 'empty' });
        await page.getByRole('tab', { name: 'Зал', exact: true }).click();
        await expect(page.getByText('Прохідна не підключена')).toBeVisible();
        await page.screenshot({ path: path.join(SHOTS, 'hall-empty-door-1440x900.png') });
    });
}
