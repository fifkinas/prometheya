import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
    expect,
    test,
    type Browser,
    type BrowserContextOptions,
    type Locator,
    type Page,
} from '@playwright/test';

/**
 * «Р-27» pass 3c: the person card in its three frames, measured in a real
 * browser — the drawer at 480 px on a desktop and the whole screen on a touch
 * panel, the page, and the phone's own «Профіль» at the two phone widths.
 *
 * Run by `npm run e2e:fit` (e2e/fit.config.ts; `FIT_PORT` picks the port), never
 * by `npm run e2e`: no backend is involved. Every `/api/` request is answered
 * here from the fixtures below, the `/ws` socket is played with no answers,
 * and a request nobody answered gets a 404 the screen has to survive.
 *
 * `P27_PROFILE_DIR` says where the screenshots and `fit.txt` go; without it
 * they land in e2e/.output/p27-profile (git-ignored).
 */

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = process.env.P27_PROFILE_DIR?.trim() || path.join(HERE, '.output', 'p27-profile');
mkdirSync(OUT, { recursive: true });
const FIT = path.join(OUT, 'fit.txt');
writeFileSync(FIT, '');
const note = (line: string) => appendFileSync(FIT, `${line}\n`);

type Theme = 'light' | 'dark';

// Test people, never a real person's full name.
const CREW = [
    { id: 17, full_name: 'Мельничук Тарас', code: '0117', spec: 'welder', order: 1 },
    { id: 18, full_name: 'Гнатюк Остап', code: '0118', spec: 'welder', order: 1 },
    { id: 21, full_name: 'Савчук Ярина', code: '0121', spec: 'solderer', order: 2 },
    { id: 22, full_name: 'Литвин Марта', code: '0122', spec: 'solderer', order: 2 },
    { id: 25, full_name: 'Бондар Іванна', code: '0125', spec: 'assembler', order: 3 },
];

const FOREMAN_SESSION = {
    status: 'success',
    worker_id: '0003',
    worker_pk: 3,
    full_name: 'Кравець Богдан',
    role: 'foreman',
    permissions: ['submit_reports', 'view_action_logs'],
};

const DIRECTOR_SESSION = {
    ...FOREMAN_SESSION,
    worker_id: '0001',
    worker_pk: 1,
    full_name: 'Ковальчук Андрій',
    role: 'director',
    permissions: [
        'submit_reports',
        'view_action_logs',
        'access_control_panel',
        'export_salary',
        'view_all_logs',
    ],
};

const today = () =>
    new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Kyiv' }).format(new Date());
const at = (hhmm: string) => `${today()}T${hhmm}:00+02:00`;

/**
 * The month the self card's figures are for: the mock's current month, so the
 * line the phone draws follows the calendar rather than the day this was written.
 */
const selfMonth = () => today().slice(0, 7);

/** A month's name in the nominative, capitalised to start a line. */
const MONTH_NAMES = [
    'Січень',
    'Лютий',
    'Березень',
    'Квітень',
    'Травень',
    'Червень',
    'Липень',
    'Серпень',
    'Вересень',
    'Жовтень',
    'Листопад',
    'Грудень',
] as const;

/** «Листопад, 6 змін» for 2026-11 and six shifts — the line the profile starts the month with. */
const monthLine = (yyyyMm: string, shifts: string) =>
    `${MONTH_NAMES[Number(yyyyMm.slice(5, 7)) - 1] ?? yyyyMm}, ${shifts}`;

/** The welder's card as the server fills it for a viewer with every right. */
function fullCard(): Record<string, unknown> {
    return {
        person: {
            id: 17,
            full_name: 'Мельничук Тарас',
            photo_version: null,
            tab_no: '0117',
            posts: ['Зварник'],
            table: { label: 'Зварка 1_0', since: at('07:52') },
            foreman: { id: 3, full_name: 'Кравець Богдан' },
            is_self: false,
        },
        badge: { available: false },
        page: true,
        // «Р-27k»: on the viewer's roster, so nothing to say about it.
        off_roster: null,
        today: {
            date: today(),
            task: 'welding',
            unit_word: 'зварювання',
            done: 84,
            norm: 140,
            tempo_min: 4.6,
            forecast: { at_tempo: '16:10', with_evening: '16:40' },
        },
        rates: [
            { post: 'Зварник', grade: 'Стандарт', hourly: 150 },
            { post: 'Паяльщик', grade: 'Учень', hourly: 110 },
        ],
        month: null,
        journal: [
            { at: at('07:52'), text: 'Взяв стіл «Зварка 1_0»' },
            { at: at('07:40'), text: 'Відмітка: присутній, 9 год' },
            { at: '2026-11-05T17:40:00+02:00', text: 'Зміну здано бригадиром Кравець Богдан' },
        ],
    };
}

/** The same card for a viewer without `export_salary`: the rates left out, nothing else. */
function noRatesCard(): Record<string, unknown> {
    return { ...fullCard(), rates: null };
}

/** The director's rights less `export_salary` — the one right the rates need. */
const NO_PAY_SESSION = {
    ...DIRECTOR_SESSION,
    permissions: DIRECTOR_SESSION.permissions.filter((right) => right !== 'export_salary'),
};

/** The phone holder's own card. */
function selfCard(): Record<string, unknown> {
    return {
        ...fullCard(),
        person: {
            ...(fullCard().person as object),
            id: 21,
            full_name: 'Савчук Ярина',
            tab_no: '0121',
            posts: ['Паяльщик'],
            table: { label: 'Пайка 2_1', since: at('07:48') },
            foreman: null,
            is_self: true,
        },
        badge: { available: true },
        page: false,
        today: {
            date: today(),
            task: 'soldering',
            unit_word: 'паяння',
            done: 46,
            norm: 90,
            tempo_min: 5.9,
            forecast: { at_tempo: '15:55', with_evening: '16:25' },
        },
        rates: [{ post: 'Паяльщик', grade: 'Стандарт', hourly: 140 }],
        month: { month: selfMonth(), shifts: 6, total: 7560 },
        journal: [
            { at: at('07:48'), text: 'Взяла стіл «Пайка 2_1»' },
            { at: '2026-11-07T17:40:00+02:00', text: 'Зміна закрита: 9 год' },
        ],
    };
}

interface Mock {
    session: object;
    card?: () => Record<string, unknown>;
    worker?: boolean;
}

async function answer(page: Page, mock: Mock): Promise<string[]> {
    const missed: string[] = [];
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
            if (p === '/api/v1/foreman/check-session') return json(mock.session);
            if (p === '/api/v1/auth/check' && mock.worker) {
                return json({
                    status: 'success',
                    worker_id: '0121',
                    worker_pk: 21,
                    worker_name: 'Савчук Ярина',
                    role: 'worker',
                    has_tg: true,
                });
            }
            if (p === '/api/v1/foreman/workers') return json(workers);
            if (p === '/api/v1/foreman/shift/current') {
                return json({
                    status: 'success',
                    shift_id: 42,
                    shift_status: 'draft',
                    attendances: CREW.slice(0, 4).map((w, index) => ({
                        id: 900 + index,
                        worker_id: w.id,
                        is_present: true,
                        hours: 9,
                        minutes: 0,
                        absence_reason: null,
                    })),
                    others_comments: [],
                    work_logs: [],
                });
            }
            if (p === '/api/v1/admin/leaderboard') {
                return json({
                    status: 'success',
                    data: workers.map((w) => ({ ...w, today_total: 0, today_output: 0 })),
                });
            }
            // The dossier's own reads: the posts as `core/schemas.py` names
            // them, and an empty attendance history.
            if (p === '/api/v1/admin/specializations') {
                return json({
                    status: 'success',
                    data: [
                        { value: 'welder', label: 'Зварник' },
                        { value: 'solderer', label: 'Паяльщик' },
                        { value: 'assembler', label: 'Комплектувальник' },
                    ],
                });
            }
            if (/^\/api\/v1\/director\/worker\/\d+\/attendance-history$/.test(p)) {
                return json({ status: 'success', data: [] });
            }
            if (p === '/api/v1/people/me/profile') return json(selfCard());
            if (/^\/api\/v1\/people\/\d+\/profile$/.test(p)) {
                return json((mock.card ?? fullCard)());
            }
            missed.push(`${route.request().method()} ${p}`);
            return route.fulfill({ status: 404, json: { detail: 'Немає в макеті.' } });
        },
    );
    await page.routeWebSocket(
        (url) => url.pathname === '/ws',
        () => undefined,
    );
    return missed;
}

async function open(browser: Browser, options: BrowserContextOptions, theme: Theme): Promise<Page> {
    const context = await browser.newContext({
        ...options,
        locale: 'uk-UA',
        timezoneId: 'Europe/Kyiv',
        serviceWorkers: 'block',
        reducedMotion: 'reduce',
        colorScheme: theme,
    });
    await context.addInitScript((choice) => {
        window.localStorage.setItem('prometheya-theme', choice);
    }, theme);
    return context.newPage();
}

/** Where an element is drawn; a case fails here rather than on a missing box. */
async function drawnAt(
    locator: Locator,
): Promise<{ x: number; y: number; width: number; height: number }> {
    const found = await locator.boundingBox();
    if (!found) throw new Error('the element is not drawn');
    return found;
}

/**
 * What the document scrolls sideways by, and the viewport it should fit. Up to
 * the scrollbar's gutter below zero where headless Chromium hides the bar.
 */
async function sideways(page: Page): Promise<number> {
    return page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
}

/**
 * Where the page ends on the right: the screen's edge less the scrollbar's
 * gutter, which `html { scrollbar-gutter: stable }` keeps («О-11», 16.12.2026)
 * even where headless Chromium hides the bar (8 px at 1440, e2e/dialog-lock.spec.ts).
 */
async function pageRight(page: Page): Promise<number> {
    return page.evaluate(
        () => document.getElementById('root')?.getBoundingClientRect().right ?? Number.NaN,
    );
}

const DESK = { viewport: { width: 1440, height: 900 } };

for (const theme of ['light', 'dark'] as const) {
    test(`drawer 1440×900 ${theme}: 480 px from the right, the screen beside it`, async ({
        browser,
    }) => {
        const page = await open(browser, DESK, theme);
        await answer(page, { session: DIRECTOR_SESSION });
        await page.goto('/foreman-dashboard');
        await page.getByText('Мельничук Тарас').first().click();

        const card = page.getByRole('dialog', { name: 'Картка людини: Мельничук Тарас' });
        await expect(card).toBeVisible();
        await expect(page).toHaveURL(/[?&]person=17/);
        const box = await drawnAt(card);
        const footer = card.getByRole('link', { name: /Відкрити сторінку/ });
        await expect(footer).toBeVisible();
        const fbox = await drawnAt(footer);
        const edge = await pageRight(page);
        note(
            `drawer-1440x900-${theme}: x=${box.x} width=${box.width} right=${box.x + box.width} ` +
                `page-right=${edge} height=${box.height} footer-bottom=${Math.round(fbox.y + fbox.height)} sideways=${await sideways(page)}`,
        );
        expect(box.width).toBe(480);
        // Flush with the page's right edge; the gutter beyond it is the scrollbar's.
        expect(box.x + box.width).toBe(edge);
        expect(edge).toBeGreaterThanOrEqual(1440 - 8);
        expect(box.height).toBe(900);
        expect(fbox.y + fbox.height).toBeLessThanOrEqual(900);
        await page.screenshot({ path: path.join(OUT, `profile-drawer-1440x900-${theme}.png`) });

        await page.keyboard.press('Escape');
        await expect(card).toBeHidden();
        await expect(page).not.toHaveURL(/person=/);
    });
}

test('drawer 1280×800 with a coarse pointer: the whole screen', async ({ browser }) => {
    const page = await open(
        browser,
        { viewport: { width: 1280, height: 800 }, hasTouch: true, isMobile: true },
        'light',
    );
    await answer(page, { session: DIRECTOR_SESSION });
    await page.goto('/foreman-dashboard');
    await page.getByText('Мельничук Тарас').first().click();

    const card = page.getByRole('dialog', { name: 'Картка людини: Мельничук Тарас' });
    await expect(card).toBeVisible();
    const coarse = await page.evaluate(() => matchMedia('(pointer: coarse)').matches);
    const box = await drawnAt(card);
    note(
        `drawer-1280x800-coarse: pointer-coarse=${String(coarse)} x=${box.x} width=${box.width} ` +
            `height=${box.height} sideways=${await sideways(page)}`,
    );
    expect(coarse).toBe(true);
    expect(box.x).toBe(0);
    expect(box.width).toBe(1280);
    await expect(card.getByRole('region', { name: 'Ставки' })).toBeVisible();
    await page.screenshot({ path: path.join(OUT, 'profile-drawer-1280x800.png') });
});

test('page 1440×900: the card over the dossier', async ({ browser }) => {
    const page = await open(browser, DESK, 'light');
    const missed = await answer(page, { session: DIRECTOR_SESSION });
    await page.goto('/panel/people/17');

    await expect(page.getByRole('heading', { name: 'Мельничук Тарас', level: 2 })).toBeVisible();
    // d0764ae1 folded the dossier into the page's one tab row «Про людину».
    await expect(
        page
            .getByRole('tablist', { name: 'Про людину' })
            .getByRole('tab', { name: 'Дані', selected: true }),
    ).toBeVisible();
    await page.waitForLoadState('networkidle');
    // `unanswered` counts the reads this mock leaves to a 404: the session's
    // own notices and the floor's live shifts and analytics, which
    // `useDirectorData` floors to empty. None feeds the card or the dossier —
    // both are asserted above — so the count is a record, not a failure.
    note(
        `profile-page-1440x900: sideways=${await sideways(page)} unanswered=${missed.length} ` +
            `(${[...new Set(missed)].join(', ')})`,
    );
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    await page.screenshot({ path: path.join(OUT, 'profile-page-1440x900.png'), fullPage: true });
});

test('no rates 1440×900: without «Оплати» the rates are the one thing missing', async ({
    browser,
}) => {
    const page = await open(browser, DESK, 'light');
    await answer(page, { session: NO_PAY_SESSION, card: noRatesCard });
    await page.goto('/foreman-dashboard?person=17');

    const card = page.getByRole('dialog', { name: 'Картка людини: Мельничук Тарас' });
    await expect(card).toBeVisible();
    await expect(card.getByRole('region', { name: 'Сьогодні' })).toBeVisible();
    await expect(card.getByRole('region', { name: 'Ставки' })).toHaveCount(0);
    await expect(card.getByRole('region', { name: 'Журнал' })).toBeVisible();
    await expect(card.getByRole('link', { name: /Відкрити сторінку/ })).toBeVisible();
    await expect(card.getByText(/₴/)).toHaveCount(0);
    note('profile-no-rates-1440x900: rates section 0, «₴» 0, page link 1, journal 1');
    await page.screenshot({ path: path.join(OUT, 'profile-no-rates-1440x900.png') });
});

for (const size of [
    { width: 390, height: 844 },
    { width: 360, height: 800 },
] as const) {
    test(`self ${size.width}×${size.height}: the phone's «Профіль»`, async ({ browser }) => {
        const page = await open(
            browser,
            { viewport: size, hasTouch: true, isMobile: true, deviceScaleFactor: 1 },
            'light',
        );
        await answer(page, { session: { status: 'error' }, worker: true });
        await page.goto('/cabinet');
        await page.getByRole('tab', { name: 'Профіль' }).click();

        await expect(page.getByRole('heading', { name: 'Мій профіль', level: 1 })).toBeVisible();
        await expect(page.getByRole('heading', { name: 'Савчук Ярина' })).toBeVisible();
        await expect(page.getByText(monthLine(selfMonth(), '6 змін'))).toBeVisible();
        await expect(page.getByRole('button', { name: /Вийти/ })).toBeVisible();
        await expect(page.getByRole('region', { name: 'Мої ставки' })).toBeVisible();
        const badge = page.getByRole('button', { name: 'Мій бейдж' });
        await expect(badge).toBeVisible();
        const dock = page.getByRole('tablist').last();
        const dbox = await drawnAt(dock);
        const bbox = await drawnAt(badge);
        const wide = await sideways(page);
        note(
            `profile-self-${size.width}x${size.height}: sideways=${wide} badge-x=${bbox.x} ` +
                `badge-width=${bbox.width} dock-bottom=${Math.round(dbox.y + dbox.height)} viewport-h=${size.height}`,
        );
        expect(wide).toBe(0);
        expect(dbox.y + dbox.height).toBeLessThanOrEqual(size.height);
        expect(bbox.x).toBeGreaterThanOrEqual(16);
        expect(bbox.x + bbox.width).toBeLessThanOrEqual(size.width - 16 + 0.5);
        await page.screenshot({
            path: path.join(OUT, `profile-self-${size.width}x${size.height}.png`),
        });
    });
}
