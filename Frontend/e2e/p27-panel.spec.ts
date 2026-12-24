import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test, type Browser, type Page } from '@playwright/test';

import * as fx from '../src/features/panel-overview/overviewFixtures.ts';
import { trend } from '../src/test/orderTrend.ts';

/**
 * «Р-27», pass 3a: the one panel «Панель» — the shell at the three pieces of
 * glass the owner approved it on (S8): the director's desktop at 1440×900,
 * the foreman's tablet at 1280×800 with a finger for a pointer, a phone at
 * 390×844.
 *
 * Run by `npm run e2e:fit` (e2e/fit.config.ts): no backend. Every `/api/`
 * request is answered here from the fixtures below, in the shapes the
 * zod schemas read; the `/ws` socket is played with no messages.
 *
 * Each case asserts that the page does not scroll sideways, measures the
 * chrome (the sidebar, the rail, the header, the rail's hit areas) into
 * `fit.txt`, and saves a screenshot. `P27_PANEL_DIR` says where; without it
 * they land in e2e/.output/p27-panel (git-ignored). `P27_BEFORE=1` runs the
 * two «before» cases instead — the old `/control-panel` and `/hr-dashboard` —
 * against a tree that still has them.
 */

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = process.env.P27_PANEL_DIR?.trim() || path.join(HERE, '.output', 'p27-panel');
const BEFORE = process.env.P27_BEFORE === '1';
mkdirSync(OUT, { recursive: true });
const FIT = path.join(OUT, 'fit.txt');

/** The house envelope most routes answer in. */
const envelope = (data: unknown) => ({ status: 'success', data });

const ALL_RIGHTS = [
    'print_labels',
    'print_trainee_labels',
    'view_own_logs',
    'view_all_logs',
    'override_attendance',
    'download_excel',
    'export_salary',
    'register_workers',
    'archive_workers',
    'submit_reports',
    'view_warehouse',
    'manage_warehouse',
    'manage_orders',
    'approve_orders',
    'manage_posts',
    'assign_roles',
    'manage_system',
    'access_control_panel',
    'print_for_others',
    'view_production',
    'manage_production',
    'erase_labels',
    'manage_printers',
    'view_action_logs',
    'manage_devices',
    'manage_accesses',
    'correct_production',
];

interface Persona {
    worker_id: string;
    worker_pk: number;
    full_name: string;
    role: string;
    role_label: string;
    rank: number;
    permissions: string[];
    landing: 'control_panel' | 'hr' | 'cabinet';
}

// Test people, not anybody on the plant's books: names as the mock-ups use them.
const DIRECTOR: Persona = {
    worker_id: '1001',
    worker_pk: 1,
    full_name: 'Гончар Світлана',
    role: 'super_admin',
    role_label: 'Директор',
    rank: 6,
    permissions: ALL_RIGHTS,
    landing: 'control_panel',
};
const FOREMAN: Persona = {
    worker_id: '2040',
    worker_pk: 40,
    full_name: 'Бондар Василь',
    role: 'sub_admin',
    role_label: 'Бригадир',
    rank: 3,
    permissions: [
        'submit_reports',
        'print_labels',
        'register_workers',
        'view_all_logs',
        'view_own_logs',
        'manage_production',
    ],
    landing: 'cabinet',
};

const WORKERS = [
    ['Гончар Світлана', 'director', '1001', 6],
    ['Бондар Василь', 'sub_admin', '2040', 3],
    ['Мельник Ірина', 'sub_admin', '2041', 3],
    ['Бондаренко Ігор', 'welder', '3101', 1],
    ['Гнатюк Роман', 'welder', '3102', 1],
    ['Кравець Максим', 'welder', '3103', 1],
    ['Олійник Дмитро', 'solderer', '3104', 1],
    ['Савчук Оксана', 'assembler', '3105', 1],
    ['Ткачук Андрій', 'packer', '3106', 1],
].map(([full_name, specialization, unique_code, role_rank], index) => ({
    id: index + 1,
    full_name,
    unique_code,
    specialization,
    system_role: index === 0 ? 'super_admin' : index < 3 ? 'sub_admin' : 'worker',
    role_rank,
    is_hidden: false,
    is_external: false,
    photo_url: null,
    // Labels printed today and the work recorded; nothing yet at the day's start.
    today_total: 0,
    today_output: 0,
}));

function sessionOf(persona: Persona) {
    return {
        status: 'success',
        ...persona,
        print_for: persona.permissions.includes('print_for_others') ? 'plant' : 'trade',
        sections: null,
        may_end_trial: persona.rank >= 5,
        asked_about_trials: false,
        is_external: false,
    };
}

const DAY = '2026-11-06';

const LIVE_SHIFTS = [
    {
        foreman_id: 2,
        foreman_name: 'Бондар Василь',
        shift_id: 501,
        status: 'draft',
        submitted_at: '',
        last_activity: `${DAY}T12:31:00+02:00`,
    },
    {
        foreman_id: 3,
        foreman_name: 'Мельник Ірина',
        shift_id: 502,
        status: 'closed',
        submitted_at: `${DAY}T12:05:00+02:00`,
    },
];

const LIVE_ATTENDANCE = WORKERS.slice(3).map((worker, index) => ({
    worker_id: worker.id,
    worker_name: worker.full_name,
    specialization: worker.specialization,
    has_conflict: false,
    marks:
        index === 2
            ? []
            : [
                  {
                      att_id: 900 + index,
                      foreman: 'Бондар Василь',
                      is_present: true,
                      hours: 8,
                      minutes: 30,
                      live_hours: 4,
                      live_minutes: 40,
                  },
              ],
}));

const CHANGES = {
    version: '1.02.20',
    built_at: `${DAY}T06:10:00+02:00`,
    seen_at: `${DAY}T06:00:00+02:00`,
    kinds: [
        { id: 'new', label: 'Нове' },
        { id: 'fixed', label: 'Виправлено' },
        { id: 'changed', label: 'Змінено' },
        { id: 'removed', label: 'Прибрано' },
    ],
    sections: [
        { id: 'main', label: 'Огляд', panel: true },
        { id: 'people', label: 'Люди', panel: true },
        { id: 'quality', label: 'Якість', panel: true },
        { id: 'phone', label: 'Телефон', panel: false },
    ],
    entries: [
        {
            at: '2026-11-05T16:20:00+02:00',
            kind: 'new',
            section: 'quality',
            text: 'Якість: сигнал, коли брак на столі вищий за звичайний.',
            by: 'Стас, програміст',
        },
        {
            at: '2026-11-04T10:05:00+02:00',
            kind: 'changed',
            section: 'people',
            text: 'Люди: явку можна змінити кільком людям одразу.',
            by: 'Стас, програміст',
        },
    ],
};

const ANALYTICS = {
    global_trends: { today: 214, last_3_days: 640, last_7_days: 1412 },
    worker_totals: {},
    print_matrix: [],
};

const PHASES = [
    { name: 'Зварка', Кількість: 198 },
    { name: 'Пайка', Кількість: 176 },
    { name: 'Збірка', Кількість: 214 },
];

/** What every route this shell and its first screens read answers. */
function answer(pathname: string, persona: Persona): { status: number; body: unknown } {
    const ok = (body: unknown) => ({ status: 200, body });
    switch (pathname) {
        case '/api/v1/foreman/check-session':
            return ok(sessionOf(persona));
        case '/api/v1/auth/check':
            return ok({ status: 'error', detail: 'no QR session' });
        case '/api/v1/auth/role-notice':
            return ok({ notice: null });
        case '/api/v1/changes':
            return ok(CHANGES);
        case '/api/v1/admin/leaderboard':
            return ok(envelope(WORKERS));
        case '/api/v1/director/shifts/live':
            return ok(envelope(LIVE_SHIFTS));
        case '/api/v1/director/shifts/live-attendance':
            return ok({ status: 'success', is_empty: false, data: LIVE_ATTENDANCE });
        case '/api/v1/director/analytics/prints':
            return ok(ANALYTICS);
        case '/api/v1/director/analytics/phases':
            return ok(envelope(PHASES));
        // «Зміна»: the foreman's own roster and today's draft, nobody marked yet.
        case '/api/v1/foreman/workers':
            return ok(WORKERS);
        case '/api/v1/foreman/shift/current':
            return ok({
                status: 'success',
                shift_id: 501,
                shift_status: 'draft',
                submitted_at: null,
                attendances: [],
                work_logs: [],
            });
        // «Р-27»: the roster's day line, nobody at work yet.
        case '/api/v1/foreman/shift/current/day':
            return ok({ date: DAY, workers: [] });
        // The warehouse's materials come as a bare list, not in an envelope.
        case '/api/v1/director/materials':
            return ok([]);
        case '/api/v1/director/worker-requests':
            return ok(envelope({ open: [], closed: [] }));
        case '/api/v1/foreman/device-requests':
            return ok({ status: 'success', requests: [] });
        case '/api/v1/auth/profile/attendance':
            return ok({
                status: 'success',
                attendance: {
                    date: DAY,
                    allowed: true,
                    marked: false,
                    is_present: false,
                    hours: 0,
                    minutes: 0,
                    absence_reason: null,
                    locked: false,
                    marked_at: null,
                },
            });
        // «Огляд», the director's first screen: the reads its cards make, in
        // the overview's own fixtures — an empty list here is not their shape.
        case '/api/v1/production/hall':
            return ok(envelope(fx.hall()));
        case '/api/v1/production/workplaces':
            return ok(envelope(fx.workplaces(DAY)));
        case '/api/v1/personnel/board':
            return ok(envelope(fx.board(DAY)));
        case '/api/v1/hik/events/day':
            return ok(envelope(fx.doorDay(DAY)));
        case '/api/v1/director/production-today':
            return ok(envelope(fx.productionToday()));
        case '/api/v1/director/quality-today':
            return ok(envelope(fx.qualityToday()));
        case '/api/v1/orders':
            return ok(envelope(fx.orders()));
        case '/api/v1/orders/counts':
            return ok(envelope({ placed: 3, shipped: 0, cancelled: 0, archived: 0, drafts: 0 }));
        case '/api/v1/order-insight/trend':
            // «ЗВ-13»: the orders board reads the day's trend beside its rows.
            return ok(envelope(trend()));
        case '/api/v1/director/action-logs':
            return ok(envelope(fx.actionLogs(DAY)));
        default:
            return ok(envelope([]));
    }
}

/** Every route a case asked, for the run's log. */
const asked = new Set<string>();

async function openAs(
    browser: Browser,
    persona: Persona,
    target: string,
    size: { width: number; height: number },
    opts: {
        coarse?: boolean;
        theme?: 'light' | 'dark';
        /** What a case answers differently from `answer`, by path. */
        replies?: Record<string, { status: number; body: unknown }>;
    } = {},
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
        appendFileSync(
            path.join(OUT, 'errors.txt'),
            `${target}: ${error.message}
${error.stack ?? ''}
`,
        ),
    );
    page.on('console', (message) => {
        if (message.type() === 'error')
            appendFileSync(
                path.join(OUT, 'errors.txt'),
                `${target} console: ${message.text()}
`,
            );
    });
    if (opts.coarse) {
        // Chromium's touch emulation alone leaves `pointer: fine` on a desktop
        // device profile; the media feature is set explicitly.
        const cdp = await context.newCDPSession(page);
        await cdp.send('Emulation.setEmulatedMedia', {
            features: [
                { name: 'pointer', value: 'coarse' },
                { name: 'any-pointer', value: 'coarse' },
                { name: 'hover', value: 'none' },
            ],
        });
    }
    // A fixed Friday noon, so the header's clock reads the same in every shot.
    await page.clock.setFixedTime(new Date('2026-11-06T12:40:00+02:00'));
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
            const url = new URL(route.request().url());
            asked.add(`${route.request().method()} ${url.pathname}`);
            const { status, body } = opts.replies?.[url.pathname] ?? answer(url.pathname, persona);
            await route.fulfill({ status, json: body });
        },
    );
    await page.routeWebSocket(
        (url) => url.pathname === '/ws' || url.pathname.startsWith('/ws/'),
        () => undefined,
    );
    await page.goto(target, { waitUntil: 'networkidle' });
    return page;
}

/** The page's own width against the viewport: a sideways scroll is a broken rule. */
async function noSidewaysScroll(page: Page): Promise<number> {
    const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow, 'the page scrolls sideways').toBeLessThanOrEqual(0);
    return overflow;
}

function record(name: string, lines: string[]): void {
    appendFileSync(FIT, [`## ${name}`, ...lines, ''].join('\n'));
}

async function shoot(page: Page, name: string): Promise<void> {
    await page.screenshot({ path: path.join(OUT, `${name}.png`) });
}

test.beforeAll(() => {
    writeFileSync(FIT, `# p27-panel fit - ${new Date().toISOString()}\n\n`, { flag: 'a' });
});

test.afterAll(() => {
    appendFileSync(FIT, `# routes asked: ${[...asked].sort().join(', ')}\n\n`);
});

test.describe('before: the three pages the panel replaces', () => {
    test.skip(!BEFORE, 'P27_BEFORE=1 only');

    test('control-panel at 1440×900', async ({ browser }) => {
        const page = await openAs(browser, DIRECTOR, '/control-panel', {
            width: 1440,
            height: 900,
        });
        await expect(page.getByRole('navigation', { name: 'Розділи панелі' })).toBeVisible();
        await shoot(page, 'control-panel-1440x900');
    });

    test('hr-dashboard at 1440×900', async ({ browser }) => {
        const page = await openAs(browser, DIRECTOR, '/hr-dashboard', {
            width: 1440,
            height: 900,
        });
        await expect(page.getByRole('navigation', { name: 'Розділи панелі' })).toBeVisible();
        await shoot(page, 'hr-dashboard-1440x900');
    });
});

/** The chrome's boxes, measured in the page. */
async function chrome(page: Page) {
    return page.evaluate(() => {
        const box = (el: Element | null) => {
            if (!el) return null;
            const r = el.getBoundingClientRect();
            return r.width === 0 && r.height === 0
                ? null
                : {
                      x: Math.round(r.x),
                      y: Math.round(r.y),
                      w: Math.round(r.width),
                      h: Math.round(r.height),
                  };
        };
        const nav = document.querySelector('[data-testid="panel-nav"]');
        const links = nav ? [...nav.querySelectorAll('a')] : [];
        const iconOverLabel = links.every((link) => {
            const icon = link.querySelector('svg');
            const label = link.querySelector('span');
            if (!icon || !label) return false;
            return icon.getBoundingClientRect().bottom <= label.getBoundingClientRect().top + 1;
        });
        const bar = document.querySelector('[data-testid="panel-header"]');
        const parts = bar ? [...bar.querySelectorAll('span, b, small, time, button')] : [];
        const clipped = parts
            .filter((el) => el.getClientRects().length > 0 && el.scrollWidth > el.clientWidth + 1)
            .map((el) => (el.textContent ?? '').trim().slice(0, 40));
        return {
            nav: box(nav),
            header: box(bar),
            headerClipped: clipped,
            headerOverflow: bar ? bar.scrollWidth - bar.clientWidth : 0,
            strip: box(document.querySelector('header[class*="md:hidden"]')),
            links: links.map((link) => ({
                text: (link.textContent ?? '').trim(),
                w: Math.round(link.getBoundingClientRect().width),
                h: Math.round(link.getBoundingClientRect().height),
            })),
            iconOverLabel,
        };
    });
}

test.describe('after: «Панель»', () => {
    test.skip(BEFORE, 'the after cases need the panel');

    for (const theme of ['dark', 'light'] as const) {
        test(`director at 1440×900, ${theme}: the sidebar of ten and a one-line bar`, async ({
            browser,
        }) => {
            const page = await openAs(
                browser,
                DIRECTOR,
                '/panel',
                { width: 1440, height: 900 },
                {
                    theme,
                },
            );
            // Since f5f59425 (P-105b) «Огляд» opens on «Сьогодні», and the
            // sidebar holds ten sections: «Друк» and «Каталог» joined.
            await expect(page).toHaveURL(/\/panel\/overview\/today$/);
            const nav = page.getByRole('navigation', { name: 'Розділи панелі' });
            await expect(nav).toBeVisible();
            await expect(nav.getByRole('link')).toHaveText([
                /Огляд/,
                /Зміна/,
                /Люди/,
                /Виробництво/,
                /Друк/,
                /Каталог/,
                /Якість/,
                /Склад/,
                /Система/,
                /Безпека/,
            ]);
            const overflow = await noSidewaysScroll(page);
            const m = await chrome(page);
            expect(m.nav?.w).toBe(224);
            // One line: 60 px and its hairline. Two lines would be ≈ 100.
            expect(m.header?.h ?? 0).toBeLessThanOrEqual(72);
            expect(m.headerClipped, 'nothing in the bar is cut').toEqual([]);
            expect(m.headerOverflow).toBeLessThanOrEqual(0);
            // S8's bar holds no search and no connection line.
            await expect(page.getByTestId('panel-header').getByText('Пошук')).toHaveCount(0);
            await expect(page.getByTestId('panel-header').getByText(/Оновлено/)).toHaveCount(0);
            record(`panel-director-1440x900-${theme}`, [
                `sidebar width: ${m.nav?.w}px`,
                `header height: ${m.header?.h}px (one line)`,
                `sidebar rows: ${m.links.map((l) => `${l.text} ${l.h}px`).join(' · ')}`,
                `sideways overflow: ${overflow}px`,
            ]);
            await shoot(page, `panel-director-1440x900-${theme}`);
        });

        test(`foreman at 1280×800 with a finger, ${theme}: the rail and «Зміна»`, async ({
            browser,
        }) => {
            const page = await openAs(
                browser,
                FOREMAN,
                '/panel',
                { width: 1280, height: 800 },
                {
                    coarse: true,
                    theme,
                },
            );
            // «Зміна»'s first tab is «Люди і години» since f5f59425.
            await expect(page).toHaveURL(/\/panel\/shift\/hours$/);
            const overflow = await noSidewaysScroll(page);
            const m = await chrome(page);
            // 96 -> 100 px in 43780089, so «Виробництво» fits whole in the rail.
            expect(m.nav?.w).toBe(100);
            expect(m.iconOverLabel, 'icon over label in the rail').toBe(true);
            for (const link of m.links) expect(link.h).toBeGreaterThanOrEqual(44);
            expect(m.headerClipped, 'nothing in the bar is cut').toEqual([]);
            expect(m.headerOverflow).toBeLessThanOrEqual(0);
            expect(m.header?.h ?? 0).toBeLessThanOrEqual(72);
            record(`panel-foreman-1280x800-${theme}`, [
                `rail width: ${m.nav?.w}px`,
                `header height: ${m.header?.h}px, nothing cut`,
                `rail hit areas: ${m.links.map((l) => `${l.text} ${l.w}×${l.h}px`).join(' · ')}`,
                `icon over label: ${m.iconOverLabel}`,
                `sideways overflow: ${overflow}px`,
            ]);
            await shoot(page, `panel-foreman-1280x800-${theme}`);
        });
    }

    test('phone at 390×844: the strip, no sidebar, no rail', async ({ browser }) => {
        const page = await openAs(
            browser,
            DIRECTOR,
            '/panel',
            { width: 390, height: 844 },
            {
                coarse: true,
            },
        );
        await expect(page).toHaveURL(/\/panel\/shift\/hours$/);
        await expect(page.getByTestId('panel-nav')).toBeHidden();
        await expect(page.getByTestId('panel-header')).toBeHidden();
        // Since 8d8c41ea the phone's sections are the dock at the bottom, not a top strip.
        await expect(page.getByRole('navigation', { name: 'Розділи', exact: true })).toBeVisible();
        const overflow = await noSidewaysScroll(page);
        const m = await chrome(page);
        await shoot(page, 'panel-phone-390x844');
        const clear = await page.evaluate(() => {
            window.scrollTo(0, document.documentElement.scrollHeight);
            const fixedAncestor = (el: Element | null): boolean => {
                for (let at = el; at; at = at.parentElement) {
                    if (getComputedStyle(at).position === 'fixed') return true;
                }
                return false;
            };
            const save = [...document.querySelectorAll('button')].find(
                (b) => (b.textContent ?? '').includes('Зберегти зміну') && fixedAncestor(b),
            );
            let bar: Element | null = save ?? null;
            while (bar && getComputedStyle(bar).position !== 'fixed') bar = bar.parentElement;
            const barTop = bar ? bar.getBoundingClientRect().top : window.innerHeight;
            const reset = [...document.querySelectorAll('button')].find(
                (b) => (b.textContent ?? '').trim() === 'Скинути явку',
            );
            let lowest = 0;
            for (const el of document.querySelectorAll('main *')) {
                // Leaves only: the page's own boxes reach the bottom by design.
                if (el.children.length > 0 || fixedAncestor(el) || el.getClientRects().length === 0)
                    continue;
                lowest = Math.max(lowest, el.getBoundingClientRect().bottom);
            }
            const low = [...document.querySelectorAll('main *')]
                .filter(
                    (el) =>
                        el.children.length === 0 &&
                        !fixedAncestor(el) &&
                        el.getClientRects().length > 0,
                )
                .sort(
                    (a, b) => b.getBoundingClientRect().bottom - a.getBoundingClientRect().bottom,
                )[0];
            return {
                lowestText: (low?.textContent ?? '').trim().slice(0, 40),
                barTop: Math.round(barTop),
                lowest: Math.round(lowest),
                resetReachable: Boolean(reset),
            };
        });
        expect(clear.resetReachable).toBe(true);
        expect(
            clear.lowest,
            `the last of the content («${clear.lowestText}») clears the save bar`,
        ).toBeLessThanOrEqual(clear.barTop);
        await shoot(page, 'panel-phone-390x844-end');
        record('panel-phone-390x844', [
            `strip height: ${m.strip?.h}px`,
            `at the end of the page: content ends at ${clear.lowest}px («${clear.lowestText}»), the save bar starts at ${clear.barTop}px`,
            `sideways overflow: ${overflow}px`,
        ]);
    });

    // «АУ-1»: the server's answer to «Зберегти зміну» stands in the save bar.
    // jsdom does no layout, so whether the button survives a long sentence is
    // asked here: on its own row above it on a phone, beside it on a tablet.
    for (const size of [
        { width: 375, height: 812 },
        { width: 1280, height: 800 },
    ]) {
        const name = `${String(size.width)}x${String(size.height)}`;
        test(`a refused «Зберегти зміну» is said in the bar at ${name}`, async ({ browser }) => {
            // The answer `process_offline_sync` gives for a day already exported.
            const refusal = 'Зміну вже вивантажено у звіт - повторне закриття неможливе';
            const page = await openAs(browser, FOREMAN, '/panel/shift/hours', size, {
                coarse: true,
                replies: {
                    '/api/v1/foreman/sync-shift': { status: 409, body: { detail: refusal } },
                    // His own day is answered: the book asks for it before a close.
                    '/api/v1/foreman/shift/current': {
                        status: 200,
                        body: {
                            status: 'success',
                            shift_id: 501,
                            shift_status: 'draft',
                            submitted_at: null,
                            attendances: WORKERS.slice(1).map((worker) => ({
                                id: worker.id,
                                worker_id: worker.id,
                                is_present: true,
                                hours: 9,
                                minutes: 0,
                                absence_reason: null,
                            })),
                            work_logs: [],
                        },
                    },
                },
            });
            const save = page.getByRole('button', { name: 'Зберегти зміну' });
            await save.click();
            await page.getByRole('button', { name: 'Так, відправити' }).click();
            const line = page.getByRole('alert').filter({ hasText: refusal });
            await expect(line).toBeVisible();
            await expect(page.getByRole('dialog')).toHaveCount(0);

            const text = await line.boundingBox();
            const button = await save.boundingBox();
            if (!text || !button) throw new Error('the bar is not laid out');
            expect(button.x, 'the button stays on the screen').toBeGreaterThanOrEqual(0);
            expect(button.x + button.width).toBeLessThanOrEqual(size.width);
            if (size.width < 768) expect(text.y + text.height).toBeLessThanOrEqual(button.y);
            else expect(text.x + text.width).toBeLessThanOrEqual(button.x);
            const cut = await line.evaluate((el) => el.scrollWidth - el.clientWidth);
            expect(cut, 'nothing of the sentence is cut').toBeLessThanOrEqual(0);
            const overflow = await noSidewaysScroll(page);
            record(`panel-shift-refused-${name}`, [
                `the sentence: ${Math.round(text.width)}×${Math.round(text.height)}px, the button: ${Math.round(button.width)}×${Math.round(button.height)}px`,
                `sideways overflow: ${overflow}px`,
            ]);
            await shoot(page, `panel-shift-refused-${name}`);
        });
    }

    test('the HR page at 1440×900 is «Люди › Список»', async ({ browser }) => {
        const page = await openAs(browser, DIRECTOR, '/hr-dashboard', { width: 1440, height: 900 });
        // d0764ae1 folded HR's «Штат» into the one list, «Люди › Список».
        await expect(page).toHaveURL(/\/panel\/people\/list$/);
        await expect(
            page
                .getByRole('tablist', { name: 'Розділ «Люди»' })
                .getByRole('tab', { name: /^Список/, selected: true }),
        ).toBeVisible();
        // The company's name stands in Latin beside its flame (4aeac242, the
        // owner's word of 28.11.2026), as on the logo; every other word is not.
        const latin = await page.evaluate(() => [
            ...new Set(
                (document.body.innerText.match(/[A-Za-z]{3,}/g) ?? []).filter(
                    (w) => w !== 'Ctrl' && w !== 'Promethea',
                ),
            ),
        ]);
        expect(latin, 'every visible word is Ukrainian').toEqual([]);
        const overflow = await noSidewaysScroll(page);
        record('panel-people-staff-1440x900', [`sideways overflow: ${overflow}px`]);
        await shoot(page, 'panel-people-staff-1440x900');
    });

    test('«Зміна» embedded at 1280×800 with a mouse', async ({ browser }) => {
        const page = await openAs(browser, DIRECTOR, '/panel/shift/hours', {
            width: 1280,
            height: 800,
        });
        await expect(page.getByRole('heading', { name: 'Панель бригадира' })).toHaveCount(0);
        const overflow = await noSidewaysScroll(page);
        const m = await chrome(page);
        expect(m.headerClipped, 'nothing in the bar is cut').toEqual([]);
        expect(m.headerOverflow).toBeLessThanOrEqual(0);
        expect(m.header?.h ?? 0).toBeLessThanOrEqual(72);
        record('panel-shift-embedded-1280x800', [
            `sidebar width: ${m.nav?.w}px`,
            `header height: ${m.header?.h}px, nothing cut`,
            `sideways overflow: ${overflow}px`,
        ]);
        await shoot(page, 'panel-shift-embedded-1280x800');
    });

    test('the old addresses lead into the panel', async ({ browser }) => {
        const page = await openAs(browser, DIRECTOR, '/director', { width: 1440, height: 900 });
        await expect(page).toHaveURL(/\/panel\/overview\/today$/);
        await page.goto('/control-panel/orders', { waitUntil: 'networkidle' });
        await expect(page).toHaveURL(/\/panel\/production\/orders$/);
    });
});
