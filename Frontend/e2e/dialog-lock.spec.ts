import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { chromium, expect, test, type Browser, type Page } from '@playwright/test';

import { makeStationView } from '../src/features/stations/stationFixtures.ts';

/**
 * A dialog over a scrolled page leaves the page where it was (the owner,
 * 16.12.2026: a day of the pay calendar opened on a scrolled person page and
 * the panel's header and side menu flew up and away).
 *
 * The page scrolls on <html> alone. A dialog locks it with a class on <html>;
 * until then it wrote `overflow: hidden` on <body>, which made <body> a scroll
 * container that never scrolls, and every `position: sticky` in the app
 * resolved against it and rode away with the page. Measured here because
 * jsdom does no layout: the header's and the side menu's top, the scroll
 * position, the x of the content and the width the scrollbar leaves, with
 * the dialog open, after a wheel over its backdrop, and after it closes.
 *
 * The desk runs once with real scrollbars (headless Chromium hides them by
 * default), so the reserved gutter is tested, not assumed: without it the
 * content widens by the bar's 8 px under the dialog. With the bars hidden the
 * gutter is still kept, as the custom `::-webkit-scrollbar` sets it, so those
 * runs draw 8 px short of the edge; the phone as Chromium emulates one has
 * overlay bars and keeps no gutter at all. The station's kiosk keeps no
 * gutter either and must not shift.
 *
 * Run by `npm run e2e:fit` (e2e/fit.config.ts), never by `npm run e2e`: every
 * `/api/` request is answered here. `DIALOG_LOCK_DIR` says where the
 * screenshots and `fit.txt` go; without it they land in
 * e2e/.output/dialog-lock (git-ignored).
 */

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = process.env.DIALOG_LOCK_DIR?.trim() || path.join(HERE, '.output', 'dialog-lock');
mkdirSync(OUT, { recursive: true });
const FIT = path.join(OUT, 'fit.txt');
writeFileSync(FIT, '');
const note = (line: string) => appendFileSync(FIT, `${line}\n`);

/** Real, space-taking scrollbars instead of headless Chromium's hidden ones. */
const CLASSIC_SCROLLBARS = {
    ignoreDefaultArgs: ['--hide-scrollbars'],
    args: ['--disable-features=OverlayScrollbar,OverlayScrollbars,FluentOverlayScrollbar'],
};

// Test people, never a real person's full name.
const CREW = [
    { id: 17, full_name: 'Мельничук Тарас', code: '0117', spec: 'welder', order: 1 },
    { id: 21, full_name: 'Савчук Ярина', code: '0121', spec: 'solderer', order: 2 },
];

const DIRECTOR_SESSION = {
    status: 'success',
    worker_id: '0001',
    worker_pk: 1,
    full_name: 'Ковальчук Андрій',
    role: 'director',
    permissions: [
        'submit_reports',
        'view_action_logs',
        'access_control_panel',
        'export_salary',
        'override_attendance',
        'view_all_logs',
    ],
};

const RATE = { amount: 180, label: 'Висока', source: 'post' };

/** The person page's reads; anything else is a 404 the page has to survive. */
async function answerPanel(page: Page): Promise<void> {
    const workers = CREW.map((w) => ({
        id: w.id,
        unique_code: w.code,
        full_name: w.full_name,
        system_role: 'worker',
        specialization: w.spec,
        spec_order: w.order,
        is_hidden: false,
    }));
    await page.route(
        (url) => url.pathname.startsWith('/api/'),
        async (route) => {
            const url = new URL(route.request().url());
            const p = url.pathname;
            const json = (body: unknown) => route.fulfill({ status: 200, json: body });
            if (p === '/api/v1/foreman/check-session') return json(DIRECTOR_SESSION);
            if (p === '/api/v1/foreman/workers') return json(workers);
            if (p === '/api/v1/admin/leaderboard') {
                return json({
                    status: 'success',
                    data: workers.map((w) => ({ ...w, today_total: 0, today_output: 0 })),
                });
            }
            if (p === '/api/v1/admin/specializations') {
                return json({
                    status: 'success',
                    data: [
                        { value: 'welder', label: 'Зварник' },
                        { value: 'solderer', label: 'Паяльщик' },
                    ],
                });
            }
            if (/^\/api\/v1\/director\/worker\/\d+\/attendance-history$/.test(p)) {
                return json({ status: 'success', data: [] });
            }
            if (p === '/api/v1/director/payments/worker/17') {
                // Half a month worked: two days paid, ten still owed (the
                // owed list under the calendar makes the page longer than
                // the screen), the rest blank cells that open for correction.
                const month = (url.searchParams.get('month') ?? '2026-12').slice(0, 7);
                const day = (n: number, paid: boolean) => ({
                    date: `${month}-${String(n).padStart(2, '0')}`,
                    hours: 9,
                    spec_code: 'welder',
                    spec_label: 'Зварник',
                    amount: 1620,
                    rate: RATE,
                    paid,
                    payout_id: paid ? 5 : null,
                    receipt: paid ? { hours: 9, amount: 1620 } : null,
                });
                const owed = Array.from({ length: 10 }, (_, i) => day(i + 3, false));
                return json({
                    status: 'success',
                    data: {
                        worker: {
                            id: 17,
                            full_name: 'Мельничук Тарас',
                            specialization: 'welder',
                            is_archived: false,
                        },
                        month,
                        rate_now: RATE,
                        days: [day(1, true), day(2, true), ...owed],
                        absences: [],
                        unpaid: owed,
                        debt: {
                            days: 10,
                            hours: 90,
                            amount: 16200,
                            oldest: owed[0]?.date ?? null,
                            by_rate: [],
                        },
                    },
                });
            }
            return route.fulfill({ status: 404, json: { detail: 'Немає в макеті.' } });
        },
    );
    await page.routeWebSocket(
        (url) => url.pathname === '/ws',
        () => undefined,
    );
}

interface Frame {
    /** The top of the sticky bar: the panel's header, or the phone's top bar. */
    header: number;
    /** The top of the side menu; null where there is none (a phone). */
    nav: number | null;
    scrollY: number;
    /** Where the person page's tab row starts. */
    contentX: number;
    /** Where the app's root box ends on the right: the gutter shows here. */
    rootRight: number;
    /** The width the page lays out in: the viewport less the scrollbar's gutter. */
    clientWidth: number;
    lockClass: boolean;
    bodyOverflow: string;
}

async function frame(page: Page): Promise<Frame> {
    return page.evaluate(() => {
        const shown = (el: Element | null) =>
            el !== null && getComputedStyle(el).display !== 'none' ? el : null;
        const header =
            shown(document.querySelector('[data-testid="panel-header"]')) ??
            [...document.querySelectorAll('header')].find((el) => shown(el) !== null) ??
            null;
        const nav = shown(document.querySelector('[data-testid="panel-nav"]'));
        const tabs = document.querySelector('[role="tablist"][aria-label="Про людину"]');
        return {
            header: Math.round(header?.getBoundingClientRect().top ?? Number.NaN),
            nav: nav ? Math.round(nav.getBoundingClientRect().top) : null,
            scrollY: Math.round(window.scrollY),
            contentX: Math.round(tabs?.getBoundingClientRect().left ?? Number.NaN),
            rootRight: Math.round(
                document.getElementById('root')?.getBoundingClientRect().right ?? Number.NaN,
            ),
            clientWidth: document.documentElement.clientWidth,
            lockClass: document.documentElement.classList.contains('dialog-open'),
            bodyOverflow: document.body.style.overflow,
        };
    });
}

const line = (f: Frame) =>
    `header=${String(f.header)} nav=${String(f.nav)} scrollY=${String(f.scrollY)} ` +
    `x=${String(f.contentX)} right=${String(f.rootRight)} clientWidth=${String(f.clientWidth)} ` +
    `lock=${String(f.lockClass)} body=${f.bodyOverflow || '-'}`;

/** Let a wheel's scroll finish before it is measured. */
const settle = (page: Page) => page.waitForTimeout(400);

const CASES = [
    {
        name: '1440x900-classic',
        width: 1440,
        height: 900,
        desktop: true,
        classic: true,
        mobile: false,
    },
    {
        name: '1440x900-hidden',
        width: 1440,
        height: 900,
        desktop: true,
        classic: false,
        mobile: false,
    },
    {
        name: '375x812-hidden',
        width: 375,
        height: 812,
        desktop: false,
        classic: false,
        mobile: false,
    },
    // A phone as Chromium emulates one: a touch screen and its own scrollbars.
    {
        name: '375x812-mobile',
        width: 375,
        height: 812,
        desktop: false,
        classic: true,
        mobile: true,
    },
] as const;

for (const size of CASES) {
    test(`person page ${size.name}: a day of the pay calendar opens over a scrolled page`, async ({
        browser: shared,
    }) => {
        const own: Browser | null = size.classic ? await chromium.launch(CLASSIC_SCROLLBARS) : null;
        const browser = own ?? shared;
        try {
            const context = await browser.newContext({
                baseURL: test.info().project.use.baseURL,
                viewport: { width: size.width, height: size.height },
                isMobile: size.mobile,
                hasTouch: size.mobile,
                locale: 'uk-UA',
                timezoneId: 'Europe/Kyiv',
                serviceWorkers: 'block',
                reducedMotion: 'reduce',
                colorScheme: 'light',
            });
            await context.addInitScript(() => {
                window.localStorage.setItem('prometheya-theme', 'light');
            });
            const page = await context.newPage();
            await answerPanel(page);
            await page.goto('/panel/people/17');

            await page
                .getByRole('tablist', { name: 'Про людину' })
                .getByRole('tab', { name: 'Оплати' })
                .click();
            const days = page.getByRole('button', { name: /^(Відкрити|Змінити) день / });
            await expect(days.first()).toBeVisible();
            await page.waitForLoadState('networkidle');

            // The page scrolled to its end, so a sticky bar has something to
            // stick against; the day clicked is one already in view, so the
            // click itself scrolls nothing.
            await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
            await settle(page);
            const inView = await days.evaluateAll((cells) =>
                cells.findLastIndex((cell) => {
                    const r = cell.getBoundingClientRect();
                    return r.top >= 80 && r.bottom <= window.innerHeight - 90;
                }),
            );
            expect(inView, 'a day of the calendar is in view').toBeGreaterThanOrEqual(0);
            const day = days.nth(inView);
            const before = await frame(page);
            note(`${size.name} before:  ${line(before)}`);
            expect(
                before.scrollY,
                'the page must be scrolled for the case to mean anything',
            ).toBeGreaterThan(100);
            if (size.classic && !size.mobile) {
                // Proof the scrollbar takes room here; otherwise the gutter
                // assertions below would pass on an overlay bar.
                expect(size.width - before.rootRight).toBeGreaterThan(0);
            }

            await day.click();
            const dialog = page.getByRole('dialog');
            await expect(dialog).toBeVisible();
            const open = await frame(page);
            note(`${size.name} open:    ${line(open)}`);
            if (size.desktop) {
                await page.screenshot({ path: path.join(OUT, `dialog-${size.name}.png`) });
            }

            // A wheel over the backdrop: the page under a dialog stays put.
            // Up, because the page stands at its end.
            await page.mouse.move(5, Math.round(size.height / 2));
            await page.mouse.wheel(0, -600);
            await settle(page);
            const wheeled = await frame(page);
            note(`${size.name} wheeled: ${line(wheeled)}`);

            // A dialog taller than the screen still scrolls inside itself.
            await dialog.evaluate((el) => {
                const tall = document.createElement('div');
                tall.dataset.tall = 'yes';
                tall.style.height = '3000px';
                el.appendChild(tall);
            });
            const box = await dialog.boundingBox();
            if (!box) throw new Error('the dialog is not drawn');
            await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
            await page.mouse.wheel(0, 500);
            await settle(page);
            const inner = await dialog.evaluate((el) => Math.round(el.scrollTop));
            const afterInner = await frame(page);
            note(`${size.name} dialog scrollTop=${String(inner)} page: ${line(afterInner)}`);
            await dialog.evaluate((el) => el.querySelector('[data-tall]')?.remove());

            await page.keyboard.press('Escape');
            await expect(page.getByRole('dialog')).toHaveCount(0);
            await expect(page.locator('[data-closing]')).toHaveCount(0);
            const closed = await frame(page);
            note(`${size.name} closed:  ${line(closed)}`);

            // The page has its scroll back.
            await page.mouse.move(Math.round(size.width / 2), Math.round(size.height / 2));
            await page.mouse.wheel(0, -200);
            await settle(page);
            const back = await frame(page);
            note(`${size.name} back:    ${line(back)}`);

            for (const [label, f] of [
                ['open', open],
                ['wheeled', wheeled],
                ['dialog scrolled', afterInner],
            ] as const) {
                expect.soft(f.header, `${label}: the header stays at the top`).toBe(before.header);
                if (size.desktop) {
                    expect.soft(f.nav, `${label}: the side menu stays at the top`).toBe(0);
                }
                expect.soft(f.scrollY, `${label}: the page does not move`).toBe(before.scrollY);
                expect.soft(f.contentX, `${label}: nothing shifts sideways`).toBe(before.contentX);
                expect
                    .soft(f.rootRight, `${label}: the scrollbar's room stays`)
                    .toBe(before.rootRight);
                expect.soft(f.lockClass, `${label}: the lock is on <html>`).toBe(true);
                expect.soft(f.bodyOverflow, `${label}: <body> is left alone`).toBe('');
            }
            expect.soft(before.header).toBe(0);
            expect.soft(inner, 'the dialog scrolls inside itself').toBeGreaterThan(0);
            expect.soft(closed.scrollY, 'closing keeps the place').toBe(before.scrollY);
            expect.soft(closed.contentX).toBe(before.contentX);
            expect.soft(closed.rootRight).toBe(before.rootRight);
            expect.soft(closed.lockClass, 'the lock is gone after the last dialog').toBe(false);
            expect.soft(closed.header).toBe(0);
            expect.soft(back.scrollY, 'the page scrolls again').toBeLessThan(closed.scrollY);
            await context.close();
        } finally {
            await own?.close();
        }
    });
}

// The «ВТК» bench with the packer at it: «Брак» opens the kiosk's dialog.
const VTK_CODE = 't1_1';
const PACKER = {
    seat_id: 1051,
    worker_id: 51,
    full_name: 'Мельник Ірина',
    post_label: 'Пакувальник',
    photo_version: null,
    bound_at: '2026-10-29T05:12:00Z',
};

test('station 1280x800-classic: a dialog on the kiosk shifts nothing', async () => {
    const browser = await chromium.launch(CLASSIC_SCROLLBARS);
    try {
        const context = await browser.newContext({
            baseURL: test.info().project.use.baseURL,
            viewport: { width: 1280, height: 800 },
            locale: 'uk-UA',
            timezoneId: 'Europe/Kyiv',
            serviceWorkers: 'block',
            reducedMotion: 'reduce',
            colorScheme: 'light',
        });
        const page = await context.newPage();
        const view = makeStationView(
            { code: VTK_CODE, station_kind: 'testing', label_uk: 'ВТК 1_1' },
            {
                current_battery: {
                    id: 7,
                    name: 'PRO-13S4P-21700-EVE50E-01',
                    display_name: null,
                    norm: 40,
                    norm_weld: null,
                    color: { bg: '#52525b', fg: '#ffffff' },
                },
                binding: PACKER,
            },
        );
        await page.route(
            (url) => url.pathname.startsWith('/api/'),
            async (route) => {
                const { pathname } = new URL(route.request().url());
                const ok = (data: unknown) =>
                    route.fulfill({ status: 200, json: { status: 'success', data } });
                if (/^\/api\/v1\/production\/station\/[^/]+$/.test(pathname)) return ok(view);
                if (pathname.endsWith('/pc-beat')) return ok({});
                if (pathname.endsWith('/orders')) return ok({ mode: 'both', orders: [] });
                if (pathname === '/api/v1/production/table-run') return ok({ run: null });
                if (pathname === '/api/v1/production/defect-reasons') {
                    return ok({ reasons: ['Погана пайка', 'Інше'], stages: [] });
                }
                return route.fulfill({ status: 404, json: { detail: 'Немає в макеті.' } });
            },
        );
        await page.routeWebSocket(
            (url) => url.pathname === '/ws',
            () => undefined,
        );
        await page.goto(`/station/${VTK_CODE}`);
        await expect(page.getByTestId('station-person')).toContainText(PACKER.full_name);

        const measure = () =>
            page.evaluate(() => {
                const root = document.querySelector('[data-testid="station-root"]');
                const box = root?.getBoundingClientRect();
                return {
                    kiosk: document.documentElement.classList.contains('kiosk'),
                    gutter: window.innerWidth - document.documentElement.clientWidth,
                    rootX: Math.round(box?.left ?? Number.NaN),
                    rootWidth: Math.round(box?.width ?? Number.NaN),
                    scrollY: Math.round(window.scrollY),
                };
            });
        const before = await measure();
        await page.getByRole('button', { name: 'Брак', exact: true }).click();
        await expect(page.getByRole('dialog')).toBeVisible();
        const open = await measure();
        await page.screenshot({ path: path.join(OUT, 'station-1280x800-classic.png') });
        note(`station before: ${JSON.stringify(before)}`);
        note(`station open:   ${JSON.stringify(open)}`);

        expect(before.kiosk).toBe(true);
        // The kiosk is laid out to the whole viewport: no scrollbar, no gutter.
        expect.soft(before.gutter).toBe(0);
        expect.soft(open.gutter).toBe(0);
        expect.soft(open.rootX).toBe(before.rootX);
        expect.soft(open.rootWidth).toBe(before.rootWidth);
        expect.soft(open.scrollY).toBe(before.scrollY);
        await context.close();
    } finally {
        await browser.close();
    }
});
