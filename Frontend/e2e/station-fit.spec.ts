import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test, type Page, type WebSocketRoute } from '@playwright/test';

import type { BatteryCard, ScanResult, StationView } from '../src/api/production.api.ts';
import { makeScanResult, makeStationView } from '../src/features/stations/stationFixtures.ts';

/**
 * «СК-17»: the station and the tablet are one screen — at every size a table
 * or a wall may have, in both themes, in every state a person meets.
 *
 * Run by `npm run e2e:fit` (e2e/fit.config.ts), never by `npm run e2e`: no
 * backend is involved. Every `/api/` request is answered here from the
 * station fixtures, the `/ws` socket is played here, and a request nobody
 * answered fails the case — so a screen that needs a new route says so
 * instead of measuring an error page.
 *
 * Each case asserts that neither the document nor the kiosk root scrolls and
 * that nothing visible lies outside the viewport (an element clipped by an
 * inner scroll box counts only for the part of it that box shows), then saves
 * a screenshot and its numbers.
 */

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = process.env.STATION_FIT_DIR?.trim() || path.join(HERE, '.output', 'station-fit');
mkdirSync(OUT, { recursive: true });

const VIEWPORTS = [
    { width: 1024, height: 768 },
    { width: 1280, height: 800 },
    { width: 1366, height: 768 },
    { width: 1920, height: 1080 },
    { width: 800, height: 1280 },
] as const;
const THEMES = ['light', 'dark'] as const;
type Theme = (typeof THEMES)[number];

/** The house envelope every route answers in. */
const envelope = (data: unknown) => ({ status: 'success', data });

interface Answer {
    status: number;
    body: unknown;
}

const ok = (data: unknown): Answer => ({ status: 200, body: envelope(data) });
const refused = (status: number, detail: string): Answer => ({ status, body: { detail } });

// The article in the shape the catalogue writes it, with the colour «Ж-8»
// gives it. Test data, as the fixtures are.
const ARTICLE = 'PRO-13S4P-21700-EVE50E-01';
const COLOR = { bg: '#1d5c8f', fg: '#ffffff' };
const CARD: BatteryCard = {
    id: 7,
    name: ARTICLE,
    display_name: null,
    cell_code: 'EVE50E',
    cells_series: 13,
    cells_parallel: 4,
    media: { photo: 'p1', model3d: null, model3d_thumb: null },
    color: COLOR,
};
const CURRENT = {
    id: 7,
    name: ARTICLE,
    display_name: null,
    norm: 40,
    norm_weld: null,
    color: COLOR,
};
const BINDING = {
    worker_id: 51,
    full_name: 'Коваленко Олег',
    post_label: 'Зварник',
    photo_version: null,
    bound_at: '2026-10-29T05:12:00Z',
};

/** A stand-in photograph: thirteen by four cells, so the preview has a picture to contain. */
const PHOTO = (() => {
    const cells: string[] = [];
    for (let row = 0; row < 4; row += 1) {
        for (let col = 0; col < 13; col += 1) {
            cells.push(
                `<circle cx="${String(30 + col * 45)}" cy="${String(40 + row * 45)}" r="19" fill="#4a7a5c" stroke="#2c4a37" stroke-width="3"/>`,
            );
        }
    }
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 610 230"><rect width="610" height="230" rx="12" fill="#d9dde3"/>${cells.join('')}</svg>`;
})();

/** An accepted weld of the colour-coded article, as the server answers it. */
function scanOk(serial: string): ScanResult {
    const base = makeScanResult(serial, 'welded');
    return {
        ...base,
        unit: { ...base.unit, battery_name: ARTICLE },
        event: { ...base.event, battery_name: ARTICLE },
        battery: CARD,
    };
}

interface StationCase {
    station: Answer;
    scans?: Answer[];
    orders?: Answer;
}

/**
 * Answer every API request of a station page from `mock`; anything else is
 * recorded and refused, and the case fails on it at the end.
 */
async function mockStation(page: Page, mock: StationCase): Promise<string[]> {
    const unanswered: string[] = [];
    const scans = [...(mock.scans ?? [])];
    await page.route(
        (url) => url.pathname.startsWith('/api/'),
        async (route) => {
            const request = route.request();
            const { pathname } = new URL(request.url());
            const method = request.method();
            let answer: Answer | null = null;
            if (method === 'GET' && /^\/api\/v1\/production\/station\/[^/]+$/.test(pathname)) {
                answer = mock.station;
            } else if (method === 'POST' && pathname.endsWith('/pc-beat')) {
                answer = ok({});
            } else if (method === 'POST' && pathname === '/api/v1/production/scan') {
                answer = scans.shift() ?? refused(409, 'Сканування в макеті скінчились.');
            } else if (method === 'GET' && pathname.endsWith('/orders')) {
                answer = mock.orders ?? ok({ mode: 'both', orders: [] });
            } else if (method === 'GET' && pathname === '/api/v1/production/batteries') {
                answer = ok([
                    {
                        id: String(CARD.id),
                        name: ARTICLE,
                        norm: 40,
                        weight: '2.9',
                        manufacturer: null,
                        cell_code: 'EVE50E',
                        display_name: null,
                        norm_weld: null,
                        cells_series: 13,
                        cells_parallel: 4,
                        media: CARD.media,
                        color: COLOR,
                    },
                ]);
            } else if (method === 'GET' && pathname === '/api/v1/production/defect-reasons') {
                answer = ok({ reasons: [], stages: [] });
            } else if (method === 'GET' && pathname.startsWith('/api/v1/catalog/battery/')) {
                await route.fulfill({ status: 200, contentType: 'image/svg+xml', body: PHOTO });
                return;
            }
            if (!answer) {
                unanswered.push(`${method} ${pathname}`);
                answer = refused(404, 'Немає в макеті.');
            }
            await route.fulfill({ status: answer.status, json: answer.body });
        },
    );
    // The station's socket: the login code on request, nothing else.
    await page.routeWebSocket(
        (url) => url.pathname === '/ws',
        (ws: WebSocketRoute) => {
            ws.onMessage((message) => {
                if (typeof message !== 'string') return;
                const frame = JSON.parse(message) as { action?: unknown };
                if (frame.action === 'get_qr') {
                    ws.send(JSON.stringify({ type: 'new_qr', session_id: 'fit-session-0001' }));
                }
            });
        },
    );
    return unanswered;
}

interface TabletSocket {
    open: 'qr' | 'locked' | 'closed';
    auth?: { print_role: 'welder' | 'solderer' | null };
    print?: 'processing' | 'success';
}

/** The tablet's socket, played to bring the kiosk to one of its screens. */
async function mockTablet(page: Page, socket: TabletSocket): Promise<string[]> {
    const unanswered: string[] = [];
    await page.route(
        (url) => url.pathname.startsWith('/api/'),
        async (route) => {
            const request = route.request();
            unanswered.push(`${request.method()} ${new URL(request.url()).pathname}`);
            await route.fulfill({ status: 404, json: { detail: 'Немає в макеті.' } });
        },
    );
    await page.routeWebSocket(
        (url) => url.pathname === '/ws',
        (ws: WebSocketRoute) => {
            if (socket.open === 'closed') {
                void ws.close();
                return;
            }
            let signedIn = false;
            ws.onMessage((message) => {
                if (typeof message !== 'string') return;
                const frame = JSON.parse(message) as { action?: unknown };
                if (frame.action === 'get_qr') {
                    if (socket.open === 'locked') {
                        ws.send(JSON.stringify({ type: 'kiosk_locked' }));
                        return;
                    }
                    ws.send(JSON.stringify({ type: 'new_qr', session_id: 'fit-session-0002' }));
                    if (socket.auth && !signedIn) {
                        signedIn = true;
                        ws.send(
                            JSON.stringify({
                                type: 'auth_success',
                                worker_id: '51',
                                worker_full_name: 'Коваленко Олег Петрович',
                                print_token: 'fit-token',
                                today_prints: { welder: 3 },
                                print_role: socket.auth.print_role,
                            }),
                        );
                    }
                } else if (frame.action === 'print' && socket.print) {
                    ws.send(JSON.stringify({ type: 'print_processing', message: 'Друк…' }));
                    if (socket.print === 'success') {
                        ws.send(JSON.stringify({ type: 'print_success', message: 'Готово' }));
                    }
                }
            });
        },
    );
    return unanswered;
}

async function useTheme(page: Page, theme: Theme): Promise<void> {
    await page.emulateMedia({ colorScheme: theme });
    await page.addInitScript((choice) => {
        try {
            window.localStorage.setItem('prometheya-theme', choice);
        } catch {
            // A page without storage still follows the emulated scheme.
        }
    }, theme);
}

/** A barcode scanner in keyboard-wedge mode, as `e2e/fixtures.ts` types one. */
async function wedgeScan(page: Page, serial: string): Promise<void> {
    await page.keyboard.type(serial);
    await page.keyboard.press('Enter');
}

/** The whole-screen flash («СК-14») is over, so the screenshot shows the screen under it. */
async function flashGone(page: Page): Promise<void> {
    await expect(page.getByTestId('scan-flash')).toHaveCount(0, { timeout: 15_000 });
}

interface Measure {
    innerWidth: number;
    innerHeight: number;
    docScrollWidth: number;
    docScrollHeight: number;
    rootScrollHeight: number;
    rootClientHeight: number;
    outside: string[];
}

/** The numbers the case asserts on, read in the page. */
async function measure(page: Page, rootTestId: string): Promise<Measure> {
    return page.evaluate((testId) => {
        const vw = window.innerWidth;
        const vh = window.innerHeight;
        const root = document.querySelector(`[data-testid="${testId}"]`);
        const outside: string[] = [];
        for (const element of Array.from(document.body.querySelectorAll('*'))) {
            const rect = element.getBoundingClientRect();
            if (rect.width === 0 || rect.height === 0) continue;
            const style = getComputedStyle(element);
            if (style.visibility === 'hidden' || style.display === 'none') continue;
            let { left, top, right, bottom } = rect;
            // What the boxes around it let show: an inner scroll box clips
            // its rows, and a row below its fold is not outside the screen.
            if (style.position !== 'fixed') {
                for (
                    let parent = element.parentElement;
                    parent && parent !== document.documentElement;
                    parent = parent.parentElement
                ) {
                    const around = getComputedStyle(parent);
                    const box = parent.getBoundingClientRect();
                    if (around.overflowX !== 'visible') {
                        left = Math.max(left, box.left);
                        right = Math.min(right, box.right);
                    }
                    if (around.overflowY !== 'visible') {
                        top = Math.max(top, box.top);
                        bottom = Math.min(bottom, box.bottom);
                    }
                    if (around.position === 'fixed') break;
                }
            }
            if (right - left < 1 || bottom - top < 1) continue;
            if (left < -1 || top < -1 || right > vw + 1 || bottom > vh + 1) {
                const id = element.getAttribute('data-testid') ?? '';
                const text = (element.textContent ?? '').trim().slice(0, 40);
                outside.push(
                    `${element.tagName.toLowerCase()}${id ? `[${id}]` : ''} «${text}» ` +
                        `${String(Math.round(left))},${String(Math.round(top))}–` +
                        `${String(Math.round(right))},${String(Math.round(bottom))}`,
                );
            }
        }
        return {
            innerWidth: vw,
            innerHeight: vh,
            docScrollWidth: document.documentElement.scrollWidth,
            docScrollHeight: document.documentElement.scrollHeight,
            rootScrollHeight: root ? root.scrollHeight : -1,
            rootClientHeight: root ? root.clientHeight : -1,
            outside,
        };
    }, rootTestId);
}

async function proveOneScreen(
    page: Page,
    name: string,
    rootTestId: string,
    unanswered: string[],
): Promise<void> {
    // The kiosk class and the no-zoom viewport are on: this is the page a
    // table shows, not the office's.
    await expect(page.locator('html')).toHaveClass(/\bkiosk\b/);
    await expect(page.locator('meta[name="viewport"]')).toHaveAttribute(
        'content',
        /user-scalable=no/,
    );
    const numbers = await measure(page, rootTestId);
    await page.screenshot({ path: path.join(OUT, `${name}.png`) });
    writeFileSync(path.join(OUT, `${name}.json`), JSON.stringify({ name, ...numbers }, null, 1));

    expect(unanswered, 'requests the spec did not answer').toEqual([]);
    expect(numbers.rootScrollHeight, 'the kiosk root is missing').toBeGreaterThan(0);
    expect(numbers.docScrollHeight).toBeLessThanOrEqual(numbers.innerHeight);
    expect(numbers.docScrollWidth).toBeLessThanOrEqual(numbers.innerWidth);
    expect(numbers.rootScrollHeight).toBeLessThanOrEqual(numbers.innerHeight);
    expect(numbers.outside, 'visible elements outside the viewport').toEqual([]);
}

const weldFree = (): StationView =>
    makeStationView({}, { current_battery: CURRENT, qr_base_url: 'https://svarog.net.ua' });
const weldBound = (): StationView =>
    makeStationView({}, { current_battery: CURRENT, binding: BINDING });
const assemblyBound = (): StationView =>
    makeStationView(
        { code: 'asm_1', station_kind: 'assembly', label_uk: 'Збирання 1' },
        { current_battery: CURRENT, binding: { ...BINDING, post_label: 'Збиральник' } },
    );

for (const viewport of VIEWPORTS) {
    for (const theme of THEMES) {
        const size = `${String(viewport.width)}x${String(viewport.height)}`;
        const name = (state: string) => `${size}-${theme}-${state}`;

        test.describe(`${size} ${theme}`, () => {
            test.use({ viewport });

            test.beforeEach(async ({ page }) => {
                await useTheme(page, theme);
            });

            test('station: free table, the login code is the work area', async ({ page }) => {
                const unanswered = await mockStation(page, {
                    station: ok(weldFree()),
                });
                await page.goto('/station/weld_1');
                await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
                await expect(page.getByRole('region', { name: 'Вхід з телефону' })).toBeVisible();
                await expect(
                    page.getByRole('img', { name: 'QR-код для входу з телефону' }),
                ).toBeVisible();
                await proveOneScreen(page, name('station-idle'), 'station-root', unanswered);
            });

            test('station: a worker at the table, no scan yet', async ({ page }) => {
                const unanswered = await mockStation(page, {
                    station: ok(weldBound()),
                });
                await page.goto('/station/weld_1');
                await expect(page.locator('header')).toContainText('Коваленко Олег');
                await expect(
                    page.getByText("Відскануйте етикетку виробу. Номер з'явиться тут."),
                ).toBeVisible();
                await proveOneScreen(page, name('station-worker'), 'station-root', unanswered);
            });

            test('station: after an accepted scan', async ({ page }) => {
                const unanswered = await mockStation(page, {
                    station: ok(weldBound()),
                    scans: [ok(scanOk('0000000017'))],
                });
                await page.goto('/station/weld_1');
                await expect(page.locator('header')).toContainText('Коваленко Олег');
                await wedgeScan(page, '0000000017');
                await expect(page.getByTestId('scan-tile')).toContainText('0000000017');
                await flashGone(page);
                await proveOneScreen(page, name('station-scan-ok'), 'station-root', unanswered);
            });

            test('station: after a refused scan', async ({ page }) => {
                const unanswered = await mockStation(page, {
                    station: ok(weldBound()),
                    scans: [
                        ok(scanOk('0000000017')),
                        refused(
                            409,
                            'Цей номер уже відсканований на цьому етапі о 09:12, Коваленко Олег. Якщо це інший акумулятор — скануйте його власну етикетку.',
                        ),
                    ],
                });
                await page.goto('/station/weld_1');
                await expect(page.locator('header')).toContainText('Коваленко Олег');
                await wedgeScan(page, '0000000017');
                await expect(page.getByTestId('scan-tile')).toContainText('0000000017');
                await flashGone(page);
                await wedgeScan(page, '0000000033');
                await expect(page.getByTestId('scan-tile')).toHaveAttribute('data-dimmed', 'true');
                await flashGone(page);
                await proveOneScreen(
                    page,
                    name('station-scan-refused'),
                    'station-root',
                    unanswered,
                );
            });

            test('station: a table the server no longer has', async ({ page }) => {
                const unanswered = await mockStation(page, {
                    station: refused(404, 'Стола з кодом «weld_9» немає.'),
                });
                await page.goto('/station/weld_9');
                await expect(
                    page.getByText('Цей ПК ще не знає, за яким столом стоїть.'),
                ).toBeVisible();
                await proveOneScreen(page, name('station-unhomed'), 'station-root', unanswered);
            });

            test('station: a PC not yet unlocked', async ({ page }) => {
                const unanswered = await mockStation(page, {
                    station: refused(401, 'Станцію не розблоковано. Введіть пароль планшета.'),
                });
                await page.goto('/station/weld_1');
                await expect(page.getByLabel('Пароль планшета')).toBeVisible();
                await proveOneScreen(page, name('station-locked'), 'station-root', unanswered);
            });

            test('station: the assembly table with the run card open', async ({ page }) => {
                const unanswered = await mockStation(page, {
                    station: ok(assemblyBound()),
                });
                await page.goto('/station/asm_1');
                await expect(
                    page.getByRole('group', { name: 'Звірте з тим, що на столі' }),
                ).toBeVisible();
                await expect(page.getByLabel('Кількість етикеток')).toBeVisible();
                await proveOneScreen(page, name('assembly-pick'), 'station-root', unanswered);
            });

            test('tablet: the password screen', async ({ page }) => {
                const unanswered = await mockTablet(page, { open: 'locked' });
                await page.goto('/tablet');
                await expect(page.getByLabel('Пароль планшета')).toBeVisible();
                await proveOneScreen(page, name('tablet-locked'), 'kiosk-root', unanswered);
            });

            test('tablet: the login code', async ({ page }) => {
                const unanswered = await mockTablet(page, { open: 'qr' });
                await page.goto('/tablet');
                await expect(page.getByRole('img', { name: 'QR-код для входу' })).toBeVisible();
                await proveOneScreen(page, name('tablet-qr'), 'kiosk-root', unanswered);
            });

            test('tablet: waiting for the server', async ({ page }) => {
                const unanswered = await mockTablet(page, { open: 'closed' });
                await page.goto('/tablet');
                await expect(page.getByText('Очікування сервера…')).toBeVisible();
                await proveOneScreen(page, name('tablet-offline'), 'kiosk-root', unanswered);
            });

            test('tablet: the role choice', async ({ page }) => {
                const unanswered = await mockTablet(page, {
                    open: 'qr',
                    auth: { print_role: null },
                });
                await page.goto('/tablet');
                await expect(page.getByRole('button', { name: 'Паяльник' })).toBeVisible();
                await proveOneScreen(page, name('tablet-role'), 'kiosk-root', unanswered);
            });

            test('tablet: the run length', async ({ page }) => {
                const unanswered = await mockTablet(page, {
                    open: 'qr',
                    auth: { print_role: 'welder' },
                });
                await page.goto('/tablet');
                await expect(page.getByLabel('Кількість наліпок')).toBeVisible();
                await proveOneScreen(page, name('tablet-amount'), 'kiosk-root', unanswered);
            });

            test('tablet: printing', async ({ page }) => {
                const unanswered = await mockTablet(page, {
                    open: 'qr',
                    auth: { print_role: 'welder' },
                    print: 'processing',
                });
                await page.goto('/tablet');
                await page.getByRole('button', { name: 'Роздрукувати' }).click();
                await expect(page.getByText('Друк…')).toBeVisible();
                await proveOneScreen(page, name('tablet-printing'), 'kiosk-root', unanswered);
            });

            test('tablet: the result', async ({ page }) => {
                const unanswered = await mockTablet(page, {
                    open: 'qr',
                    auth: { print_role: 'welder' },
                    print: 'success',
                });
                await page.goto('/tablet');
                await page.getByRole('button', { name: 'Роздрукувати' }).click();
                await expect(page.getByText('Готово!')).toBeVisible();
                await proveOneScreen(page, name('tablet-result'), 'kiosk-root', unanswered);
            });
        });
    }
}
