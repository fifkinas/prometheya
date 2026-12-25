import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test, type Page, type WebSocketRoute } from '@playwright/test';

import type {
    BatteryCard,
    LabelRunView,
    ScanResult,
    StationDayFeed,
    StationOrder,
    StationView,
} from '../src/api/production.api.ts';
import { makeLabelRun } from '../src/features/production/labelRunFixtures.ts';
import { FLASH_TIMING } from '../src/features/stations/scanFlashCue.ts';
import { makeScanResult, makeStationView } from '../src/features/stations/stationFixtures.ts';
import { serialForPeople } from '../src/lib/serial.ts';

/**
 * «СК-17»: the station is one screen — at every size a table may have, in
 * both themes, in every state a person meets. (The wall kiosk `/tablet` and
 * its seven cases left with «СК-9b», 11.11.2026.)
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
 *
 * At 1024×768 and 1280×800 it also photographs the scan flash at its peak and
 * the screen it leaves, after a good and after a refused scan, and records one
 * short video per screen and theme: a free table, a sign-in, a good scan, a
 * refused one, a good scan of an article of another colour group.
 *
 * The «ВТК» table, where the packer sits, has its own states («СК-15»: the
 * scan records «Готово», «Брак» is pressed before the scan): free, the person
 * at it, a scan recorded, «Брак» waiting for its scan, the defect recorded,
 * and the chain rule's refusal of a pack not yet soldered — with its peaks
 * and its own video at the two eye sizes.
 */

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = process.env.STATION_FIT_DIR?.trim() || path.join(HERE, '.output', 'station-fit');
mkdirSync(OUT, { recursive: true });

const VIEWPORTS = [
    // «Р-27w-1» (P-217 W11): the 11" tablet on the assembly table with the
    // browser's own bar, and the same tablet without the system's side bar.
    { width: 962, height: 601 },
    { width: 1006, height: 601 },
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

/**
 * What every live scan and verdict carries besides its own fields since the
 * offline outbox («СК-20», `scanOutbox.send`): the beep's id and clock, the
 * send time, and the id the page's beat declared. Their values are minted in
 * the page, so only their presence is checked.
 */
const BEEP_FIELDS = {
    client_id: expect.any(String),
    scanned_at: expect.any(String),
    sent_at: expect.any(String),
    device_id: expect.any(String),
};

// Two articles in the shape the catalogue writes them, each with the colour
// of its group as «Ж-8» seeds it: «EVE» graphite, «Samsung» green. Test data,
// as the fixtures are.
const ARTICLE = 'PRO-13S4P-21700-EVE50E-01';
const COLOR = { bg: '#52525b', fg: '#ffffff' };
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
const SAMSUNG_CARD: BatteryCard = {
    id: 8,
    name: 'PRO-14S4P-21700-50S-01',
    display_name: null,
    cell_code: '50S',
    cells_series: 14,
    cells_parallel: 4,
    media: { photo: 'p2', model3d: null, model3d_thumb: null },
    color: { bg: '#226e36', fg: '#ffffff' },
};
const CARDS = [CARD, SAMSUNG_CARD];
const CURRENT = {
    id: 7,
    name: ARTICLE,
    display_name: null,
    norm: 40,
    norm_weld: null,
    color: COLOR,
};
const BINDING = {
    seat_id: 1051,
    worker_id: 51,
    full_name: 'Коваленко Олег',
    post_label: 'Зварник',
    photo_version: null,
    bound_at: '2026-10-29T05:12:00Z',
};

/** A stand-in photograph: the card's cells in rows, so the preview has a picture to contain. */
function packPicture(card: BatteryCard): string {
    const series = card.cells_series ?? 1;
    const parallel = card.cells_parallel ?? 1;
    const width = 30 + series * 45;
    const height = 40 + parallel * 45;
    const cells: string[] = [];
    for (let row = 0; row < parallel; row += 1) {
        for (let col = 0; col < series; col += 1) {
            cells.push(
                `<circle cx="${String(30 + col * 45)}" cy="${String(40 + row * 45)}" r="19" fill="#4a7a5c" stroke="#2c4a37" stroke-width="3"/>`,
            );
        }
    }
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${String(width)} ${String(height)}"><rect width="${String(width)}" height="${String(height)}" rx="12" fill="#d9dde3"/>${cells.join('')}</svg>`;
}

/** An accepted weld of a colour-coded article, as the server answers it. */
function scanOk(serial: string, card: BatteryCard = CARD): ScanResult {
    const base = makeScanResult(serial, 'welded');
    return {
        ...base,
        unit: { ...base.unit, battery_id: card.id, battery_name: card.name },
        event: { ...base.event, battery_name: card.name },
        battery: card,
    };
}

// The «ВТК» bench, where the packer sits (there is no packing station kind):
// a scan puts the pack up, a tap on «Готово» or «Брак» records it.
const VTK_CODE = 't1_1';
const PACKER = { ...BINDING, full_name: 'Мельник Ірина', post_label: 'Пакувальник' };
// The five reasons the defect-reasons migration seeds (d2f9a4c1e7b6) and the
// stages `core.defects.DEFECT_STAGES` derives: the phases, then «ВТК».
const VTK_DEFECT_OPTIONS = {
    reasons: [
        'Погана пайка',
        'Брак елемента',
        'Пошкоджений корпус',
        'Не тримає напругу',
        'Інше',
    ].map((code, index) => ({ id: index + 1, code })),
    stages: ['Паяння', 'Зварювання', 'Збірка', 'ВТК'],
};
// `production_service.NOT_SOLDERED`, the chain rule's refusal at the testing
// table, verbatim.
const NOT_SOLDERED = 'Цей виріб ще не пройшов паяння - відправте його на ділянку паяння.';

/** The testing table's verdict as the server answers it (`record_test_result`). */
function verdictResult(
    serial: string,
    verdict: 'ok' | 'defect',
    card: BatteryCard = CARD,
): ScanResult {
    const base = scanOk(serial, card);
    const defect = verdict === 'defect';
    return {
        ...base,
        unit: {
            ...base.unit,
            current_stage: defect ? 'defect' : 'ready',
            defect_reason: defect ? 'Погана пайка' : null,
            defect_stage: defect ? 'ВТК' : null,
        },
        event: {
            ...base.event,
            stage: defect ? 'tested_defect' : 'tested_ok',
            workplace_code: VTK_CODE,
            worker_name: PACKER.full_name,
            defect_reason: defect ? 'Погана пайка' : null,
            defect_stage: defect ? 'ВТК' : null,
        },
        credited: {
            seat_id: PACKER.seat_id,
            worker_id: PACKER.worker_id,
            full_name: PACKER.full_name,
        },
        message: `Зараховано: ${PACKER.full_name}.`,
    };
}

interface StationCase {
    /** The station's own GET; a function when a case changes it midway (a sign-in). */
    station: Answer | (() => Answer);
    scans?: Answer[];
    /** The testing table's verdicts (`POST /test-result`), in order. */
    verdicts?: Answer[];
    /** Every verdict body the page sent, for a case that checks what was recorded. */
    verdictsSent?: unknown[];
    defectOptions?: Answer;
    orders?: Answer;
    /** The answer to a run of labels (`POST /units`), for a case that presses the print. */
    run?: Answer;
    /** Handed the station's socket, for a case that plays the server's pushes. */
    onSocket?: (ws: WebSocketRoute) => void;
    /** «Р-27w-1»: «Мій день» (`GET /station/{code}/day`); an empty day when absent. */
    day?: Answer;
    /** «ДР-2»: the table's unfinished run, read on opening and followed by its id. */
    tableRun?: LabelRunView;
    /** The product list (`GET /batteries`); the two fixture cards when absent. */
    batteries?: Answer;
}

/**
 * Answer every API request of a station page from `mock`; anything else is
 * recorded and refused, and the case fails on it at the end.
 */
async function mockStation(page: Page, mock: StationCase): Promise<string[]> {
    const unanswered: string[] = [];
    const scans = [...(mock.scans ?? [])];
    const verdicts = [...(mock.verdicts ?? [])];
    await page.route(
        (url) => url.pathname.startsWith('/api/'),
        async (route) => {
            const request = route.request();
            const { pathname } = new URL(request.url());
            const method = request.method();
            let answer: Answer | null = null;
            if (method === 'GET' && /^\/api\/v1\/production\/station\/[^/]+$/.test(pathname)) {
                answer = typeof mock.station === 'function' ? mock.station() : mock.station;
            } else if (method === 'POST' && pathname.endsWith('/pc-beat')) {
                answer = ok({});
            } else if (method === 'POST' && pathname === '/api/v1/production/scan') {
                answer = scans.shift() ?? refused(409, 'Сканування в макеті скінчились.');
            } else if (method === 'POST' && pathname === '/api/v1/production/test-result') {
                mock.verdictsSent?.push(request.postDataJSON());
                answer = verdicts.shift() ?? refused(409, 'Вердикти в макеті скінчились.');
            } else if (method === 'POST' && pathname === '/api/v1/production/units') {
                answer = mock.run ?? null;
            } else if (method === 'GET' && pathname.endsWith('/orders')) {
                answer = mock.orders ?? ok({ mode: 'both', orders: [] });
            } else if (method === 'GET' && pathname === '/api/v1/production/table-labels') {
                // «ДР-6»: the table's «Передрукувати» read — a table that printed nothing.
                answer = ok({
                    open: { runs: [], shown: 0, total: 0, limit: 200 },
                    scanned: 0,
                    history: null,
                });
            } else if (method === 'GET' && pathname === '/api/v1/production/table-run') {
                // «ДР-2»: no run of labels is open at this table, unless the case has one.
                answer = ok({ run: mock.tableRun ?? null });
            } else if (method === 'GET' && /^\/api\/v1\/production\/runs\/\d+$/.test(pathname)) {
                answer = mock.tableRun ? ok(mock.tableRun) : null;
            } else if (
                method === 'GET' &&
                /^\/api\/v1\/production\/station\/[^/]+\/day$/.test(pathname)
            ) {
                answer =
                    mock.day ??
                    ok({
                        seat_id: BINDING.seat_id,
                        person_id: BINDING.worker_id,
                        rows: [],
                        has_more: false,
                    });
            } else if (method === 'GET' && pathname === '/api/v1/production/batteries') {
                answer =
                    mock.batteries ??
                    ok(
                        CARDS.map((card) => ({
                            id: String(card.id),
                            name: card.name,
                            norm: 40,
                            weight: '2.9',
                            manufacturer: null,
                            cell_code: card.cell_code,
                            display_name: null,
                            norm_weld: null,
                            cells_series: card.cells_series,
                            cells_parallel: card.cells_parallel,
                            media: card.media,
                            color: card.color,
                        })),
                    );
            } else if (method === 'GET' && pathname === '/api/v1/production/defect-reasons') {
                answer = mock.defectOptions ?? ok({ reasons: [], stages: [] });
            } else if (
                method === 'GET' &&
                /^\/api\/v1\/production\/station\/[^/]+\/people\/\d+\/photo$/.test(pathname)
            ) {
                // «Р-27n»: the planned person's face, a plain 3:4 placeholder.
                await route.fulfill({
                    status: 200,
                    contentType: 'image/svg+xml',
                    body: '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"><rect width="300" height="400" fill="#8a8f98"/></svg>',
                });
                return;
            } else if (method === 'GET' && pathname.startsWith('/api/v1/catalog/battery/')) {
                const id = Number(/^\/api\/v1\/catalog\/battery\/(\d+)\//.exec(pathname)?.[1]);
                const card = CARDS.find((candidate) => candidate.id === id) ?? CARD;
                await route.fulfill({
                    status: 200,
                    contentType: 'image/svg+xml',
                    body: packPicture(card),
                });
                return;
            }
            if (!answer) {
                unanswered.push(`${method} ${pathname}`);
                answer = refused(404, 'Немає в макеті.');
            }
            await route.fulfill({ status: answer.status, json: answer.body });
        },
    );
    // The station's socket as the server plays it: the topic subscription is
    // confirmed (so the header shows the table live, as on the floor), the
    // login code comes on request, and a case may push more through onSocket.
    await page.routeWebSocket(
        (url) => url.pathname === '/ws',
        (ws: WebSocketRoute) => {
            ws.onMessage((message) => {
                if (typeof message !== 'string') return;
                const frame = JSON.parse(message) as { action?: unknown; topic?: unknown };
                if (frame.action === 'get_table_qr') {
                    // «СК-23»: the table's one code, asked by the station page.
                    ws.send(
                        JSON.stringify({ type: 'new_table_qr', session_id: 'fit-session-0001' }),
                    );
                } else if (frame.action === 'subscribe' && typeof frame.topic === 'string') {
                    ws.send(JSON.stringify({ type: 'subscribed', topic: frame.topic }));
                }
            });
            mock.onSocket?.(ws);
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

/**
 * The whole-screen flash («СК-14») is over, so the screenshot shows the screen
 * under it. A refusal settles faint with its card and leaves eight seconds
 * from the scan since «Р-27p»; the settled step is taken as its end here, so
 * the run does not wait out the hold.
 */
async function flashGone(page: Page): Promise<void> {
    await expect(
        page.locator('[data-testid="scan-flash"]:not([data-tone="refused"][data-step="settled"])'),
    ).toHaveCount(0, { timeout: 15_000 });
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
                        `${String(Math.round(left))},${String(Math.round(top))}-` +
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
/** «Р-27n»: made-up people today's plan puts at the free welding table. */
const PLANNED_ONE = {
    worker_id: 41,
    full_name: 'Тестенко Петро Олександрович',
    post_label: 'Зварник',
    photo_version: 6,
};
const PLANNED_TWO = {
    worker_id: 42,
    full_name: 'Пробний Олег',
    post_label: 'Паяльщик',
    photo_version: null,
};
/** The longest name a card may carry: it goes under the photo, never cut mid-word. */
const PLANNED_LONG = {
    ...PLANNED_ONE,
    full_name: 'Тестенко-Довгопрізвищенко Петро Олександрович',
};
const weldPlanned = (people: (typeof PLANNED_ONE | typeof PLANNED_TWO)[]): StationView =>
    makeStationView(
        {},
        {
            current_battery: CURRENT,
            qr_base_url: 'https://svarog.net.ua',
            plan: {
                people,
                posts: [],
                note: 'До обіду',
                frame_label: null,
                reserved: true,
                seated_by: 'Зразковий Майстер',
            },
        },
    );
/** The code's side on the planned free table, as P-165's picture F-B measures it. */
const PLANNED_MIN_SIDE: Record<string, number> = {
    '1024x768': 400,
    '1280x800': 440,
    '1366x768': 400,
    '1920x1080': 600,
    '800x1280': 300,
};
const weldBound = (): StationView =>
    makeStationView({}, { current_battery: CURRENT, binding: BINDING });
const assemblyBound = (): StationView =>
    makeStationView(
        { code: 'asm_1', station_kind: 'assembly', label_uk: 'Збирання 1' },
        { current_battery: CURRENT, binding: { ...BINDING, post_label: 'Збиральник' } },
    );
/** «ПГ-1»: a revoked table PC with a long name — the longest not-ready sentence. */
const PRINTER_REMOVED: NonNullable<StationView['printer']> = {
    label_uk: 'Принтер столу «Місце Збирання 1_1»',
    own: true,
    state: 'agent_offline',
    detail: 'Принтер столу «Місце Збирання 1_1» не друкує: ПК столу «Збирання 1_1 біля вікна» прибрано з системи 21.11. Покличте адміністратора: Панель → Пристрої → ПК «Збирання 1_1 біля вікна» → «Зареєструвати знову».',
    short: 'Принтер: ПК прибрано з системи',
    last_seen_at: null,
};
/** The «ВТК» table, free or with the packer at it, and the day's verdicts so far. */
const vtkView = (bound: boolean): StationView =>
    makeStationView(
        { code: VTK_CODE, station_kind: 'testing', label_uk: 'ВТК 1_1' },
        {
            current_battery: CURRENT,
            qr_base_url: 'https://svarog.net.ua',
            binding: bound ? PACKER : null,
            today: {
                printed: 41,
                assembled: 0,
                welded: 0,
                soldered: 0,
                tested_ok: 12,
                tested_defect: 1,
            },
        },
    );

/** The packer's header and the bench's standing sentence: the screen before any scan. */
async function vtkReady(page: Page): Promise<void> {
    await page.goto(`/station/${VTK_CODE}`);
    await expect(page.getByTestId('station-person')).toContainText(PACKER.full_name);
    await expect(page.getByText('Скан записує «Готово».', { exact: false })).toBeVisible();
}

/** «Брак» pressed: the reasons are up and the next scan is the defect. */
async function vtkArmDefect(page: Page): Promise<void> {
    await page.getByRole('button', { name: 'Брак', exact: true }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toContainText('Наступний скан запише брак.');
    await dialog.getByRole('button', { name: 'Погана пайка' }).click();
    await expect(dialog.getByRole('button', { name: 'ВТК' })).toHaveAttribute(
        'aria-pressed',
        'true',
    );
}

for (const viewport of VIEWPORTS) {
    for (const theme of THEMES) {
        const size = `${String(viewport.width)}x${String(viewport.height)}`;
        const name = (state: string) => `${size}-${theme}-${state}`;
        const upright = viewport.height > viewport.width;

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
                await expect(page.getByRole('region', { name: 'Код столу' }).first()).toBeVisible();
                await expect(
                    page.getByRole('img', { name: 'QR-код столу для входу з телефону' }),
                ).toBeVisible();
                await proveOneScreen(page, name('station-idle'), 'station-root', unanswered);
            });

            for (const [state, people] of [
                ['planned-one', [PLANNED_ONE]],
                ['planned-long', [PLANNED_LONG]],
                ['planned-two', [PLANNED_ONE, PLANNED_TWO]],
            ] as const) {
                test(`station: free table, ${state} («Р-27n»)`, async ({ page }) => {
                    const unanswered = await mockStation(page, {
                        station: ok(weldPlanned([...people])),
                    });
                    await page.goto('/station/weld_1');
                    const tile = page.getByTestId('free-table-planned');
                    await expect(tile).toBeVisible();
                    await expect(tile).toContainText('Сьогодні за цим столом');
                    await expect(tile).toContainText(people[0].full_name);
                    await expect(page.getByRole('button', { name: 'Брак' })).toHaveCount(0);
                    // The code keeps the design's size whatever the people.
                    const symbol = await page.getByTestId('login-symbol').boundingBox();
                    expect(symbol?.width ?? 0).toBeGreaterThanOrEqual(PLANNED_MIN_SIDE[size] ?? 0);
                    // The approved picture: the name beside the photo on the
                    // tablet and the monitor, under it at 1024; a name whose
                    // longest word does not fit the column goes under too.
                    const where = {
                        '1280x800': 'beside',
                        '1920x1080': 'beside',
                        '1024x768': 'under',
                    }[size as '1280x800' | '1920x1080' | '1024x768'] as string | undefined;
                    if (state === 'planned-one' && where) {
                        await expect(page.getByTestId('planned-row')).toHaveAttribute(
                            'data-name',
                            where,
                        );
                    }
                    if (state === 'planned-long' && size === '1024x768') {
                        await expect(page.getByTestId('planned-row')).toHaveAttribute(
                            'data-name',
                            'under',
                        );
                    }
                    // The name wraps inside its column; nothing is cut.
                    const cut = await tile.evaluate((root) =>
                        Array.from(root.querySelectorAll('p'))
                            .filter((p) => p.scrollWidth > p.clientWidth + 1)
                            .map((p) => p.textContent ?? ''),
                    );
                    expect(cut, 'clipped lines').toEqual([]);
                    await proveOneScreen(
                        page,
                        name(`station-${state}`),
                        'station-root',
                        unanswered,
                    );
                });
            }

            test('station: a worker at the table, no scan yet', async ({ page }) => {
                const unanswered = await mockStation(page, {
                    station: ok(weldBound()),
                });
                await page.goto('/station/weld_1');
                await expect(page.getByTestId('station-person')).toContainText('Коваленко Олег');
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
                await expect(page.getByTestId('station-person')).toContainText('Коваленко Олег');
                await wedgeScan(page, '0000000017');
                await expect(page.getByTestId('scan-tile')).toContainText('№ 17');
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
                            'Цей номер уже відсканований на цьому етапі о 09:12, Коваленко Олег. Якщо це інший акумулятор - скануйте його власну етикетку.',
                        ),
                    ],
                });
                await page.goto('/station/weld_1');
                await expect(page.getByTestId('station-person')).toContainText('Коваленко Олег');
                await wedgeScan(page, '0000000017');
                await expect(page.getByTestId('scan-tile')).toContainText('№ 17');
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
                    station: refused(404, 'Столу з кодом «weld_9» немає.'),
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

            // «Р-27w-1» (P-217 W1): a held assembly table lying on its side is
            // the desk; today's frame and its run card stay upright only.
            if (upright) {
                test('station: the assembly table with the run card open', async ({ page }) => {
                    const unanswered = await mockStation(page, {
                        station: ok(assemblyBound()),
                    });
                    await page.goto('/station/asm_1');
                    // «СК-19»: nothing is picked after a load; the offer is one tap.
                    await page
                        .getByRole('button', { name: `Поточний на заводі: ${ARTICLE}` })
                        .click();
                    await expect(
                        page.getByRole('group', { name: 'Звірте з тим, що на столі' }),
                    ).toBeVisible();
                    await expect(page.getByLabel('Кількість етикеток')).toBeVisible();
                    await proveOneScreen(page, name('assembly-pick'), 'station-root', unanswered);
                });

                test('station: the assembly table whose printer PC was removed', async ({
                    page,
                }) => {
                    // «ПГ-1»: the longest sentence the server writes, whole in the
                    // body, its short form whole in the strip, the run card still
                    // on one screen with its print button.
                    const unanswered = await mockStation(page, {
                        station: ok({ ...assemblyBound(), printer: PRINTER_REMOVED }),
                    });
                    await page.goto('/station/asm_1');
                    await page
                        .getByRole('button', { name: `Поточний на заводі: ${ARTICLE}` })
                        .click();
                    await expect(page.getByTestId('printer-not-ready')).toHaveText(
                        PRINTER_REMOVED.detail ?? '',
                    );
                    await expect(page.getByTestId('printer-not-ready')).toBeInViewport({
                        ratio: 0.98,
                    });
                    await expect(page.getByTestId('printer-strip')).toHaveText(
                        PRINTER_REMOVED.short ?? '',
                    );
                    await expect(page.getByLabel('Кількість етикеток')).toBeVisible();
                    await proveOneScreen(
                        page,
                        name('assembly-printer-removed'),
                        'station-root',
                        unanswered,
                    );
                });
            }

            test('ВТК: free table, the login code is the work area', async ({ page }) => {
                const unanswered = await mockStation(page, {
                    station: ok(vtkView(false)),
                    defectOptions: ok(VTK_DEFECT_OPTIONS),
                });
                await page.goto(`/station/${VTK_CODE}`);
                await expect(
                    page.getByRole('img', { name: 'QR-код столу для входу з телефону' }),
                ).toBeVisible();
                await proveOneScreen(page, name('vtk-idle'), 'station-root', unanswered);
            });

            test('ВТК: the packer at the table, no scan yet', async ({ page }) => {
                const unanswered = await mockStation(page, {
                    station: ok(vtkView(true)),
                    defectOptions: ok(VTK_DEFECT_OPTIONS),
                });
                await vtkReady(page);
                await expect(
                    page.getByText("Відскануйте етикетку виробу. Номер з'явиться тут."),
                ).toBeVisible();
                await proveOneScreen(page, name('vtk-worker'), 'station-root', unanswered);
            });

            test('ВТК: a scan, and «Готово» is recorded', async ({ page }) => {
                const sent: unknown[] = [];
                const unanswered = await mockStation(page, {
                    station: ok(vtkView(true)),
                    defectOptions: ok(VTK_DEFECT_OPTIONS),
                    verdicts: [ok(verdictResult('0000000017', 'ok'))],
                    verdictsSent: sent,
                });
                await vtkReady(page);
                await wedgeScan(page, '0000000017');
                await expect(page.getByTestId('scan-tile')).toContainText('№ 17');
                await expect(page.getByTestId('scan-tile')).toContainText('ВТК: готово');
                await flashGone(page);
                expect(sent).toEqual([
                    {
                        serial: '0000000017',
                        verdict: 'ok',
                        workplace_code: VTK_CODE,
                        ...BEEP_FIELDS,
                    },
                ]);
                await proveOneScreen(page, name('vtk-ok'), 'station-root', unanswered);
            });

            test('ВТК: «Брак» pressed, waiting for the scan', async ({ page }) => {
                const unanswered = await mockStation(page, {
                    station: ok(vtkView(true)),
                    defectOptions: ok(VTK_DEFECT_OPTIONS),
                    verdicts: [ok(verdictResult('0000000017', 'ok'))],
                });
                await vtkReady(page);
                await wedgeScan(page, '0000000017');
                await expect(page.getByTestId('scan-tile')).toContainText('№ 17');
                await flashGone(page);
                await vtkArmDefect(page);
                await proveOneScreen(page, name('vtk-defect-armed'), 'station-root', unanswered);
            });

            test('ВТК: the scan after «Брак», the defect recorded', async ({ page }) => {
                const sent: unknown[] = [];
                const unanswered = await mockStation(page, {
                    station: ok(vtkView(true)),
                    defectOptions: ok(VTK_DEFECT_OPTIONS),
                    verdicts: [
                        ok(verdictResult('0000000017', 'ok')),
                        ok(verdictResult('0000000025', 'defect')),
                    ],
                    verdictsSent: sent,
                });
                await vtkReady(page);
                await wedgeScan(page, '0000000017');
                await expect(page.getByTestId('scan-tile')).toContainText('№ 17');
                await flashGone(page);
                await vtkArmDefect(page);
                await wedgeScan(page, '0000000025');
                await expect(page.getByRole('dialog')).toHaveCount(0);
                await expect(page.getByTestId('scan-tile')).toContainText('№ 25');
                await expect(page.getByTestId('scan-tile')).toContainText('ВТК: брак');
                await flashGone(page);
                expect(sent[1]).toEqual({
                    serial: '0000000025',
                    verdict: 'defect',
                    defect_reason: 'Погана пайка',
                    defect_stage: 'ВТК',
                    workplace_code: VTK_CODE,
                    ...BEEP_FIELDS,
                });
                await proveOneScreen(page, name('vtk-defect'), 'station-root', unanswered);
            });

            test('ВТК: a pack not yet soldered is refused', async ({ page }) => {
                const unanswered = await mockStation(page, {
                    station: ok(vtkView(true)),
                    defectOptions: ok(VTK_DEFECT_OPTIONS),
                    verdicts: [ok(verdictResult('0000000017', 'ok')), refused(409, NOT_SOLDERED)],
                });
                await vtkReady(page);
                await wedgeScan(page, '0000000017');
                await expect(page.getByTestId('scan-tile')).toContainText('№ 17');
                await flashGone(page);
                await wedgeScan(page, '0000000052');
                await expect(page.getByTestId('scan-tile')).toHaveAttribute('data-dimmed', 'true');
                await expect(page.getByText(NOT_SOLDERED).first()).toBeVisible();
                await flashGone(page);
                await proveOneScreen(page, name('vtk-refused'), 'station-root', unanswered);
            });
        });
    }
}

/*
 * For the owner's eye (29.10.2026): the scan as a person at the table sees
 * it, on his touch monitor at a1_0 (1024×768) and on the tablet (1280×800).
 * The flash itself («СК-14», ScanFlash) is not changed by any of this.
 */
const EYE_VIEWPORTS = [
    { width: 1024, height: 768 },
    { width: 1280, height: 800 },
] as const;

const REFUSAL =
    'Цей номер уже відсканований на цьому етапі о 09:12, Коваленко Олег. Якщо це інший акумулятор - скануйте його власну етикетку.';

/** A pause the person watching the recording needs; nothing in the page waits on it. */
const hold = (ms: number) =>
    new Promise<void>((resolve) => {
        setTimeout(resolve, ms);
    });

const weldLive = (bound: boolean): StationView =>
    makeStationView(
        {},
        {
            current_battery: CURRENT,
            qr_base_url: 'https://svarog.net.ua',
            binding: bound ? BINDING : null,
        },
    );

/**
 * Every delay ScanFlash schedules: the end of the solid step, the end of the
 * rest, and the end of the flash (the card's hold since «Р-27p»).
 */
const FLASH_DELAYS = Object.values(FLASH_TIMING).flatMap(({ solidMs, restMs, holdMs }) => [
    solidMs,
    solidMs + restMs,
    solidMs + restMs + holdMs,
]);

interface FlashHold {
    on: boolean;
    release: () => void;
}

/**
 * The flash's peak is its solid step — 150 ms green, 250 ms red — shorter
 * than a screenshot takes on a busy machine. So the page's `setTimeout`, while
 * the hold is on, keeps back any timer of exactly one of the flash's delays,
 * and the release schedules them again with the same delays: the flash stays
 * solid for the shot and then runs its course as it would have. ScanFlash
 * itself is untouched; the check after the shot proves the layer was still up.
 */
async function installFlashHold(page: Page): Promise<void> {
    await page.addInitScript((delays: number[]) => {
        const schedule = window.setTimeout.bind(window);
        const held: { run: () => void; delay: number }[] = [];
        const hold: FlashHold = {
            on: false,
            release() {
                hold.on = false;
                for (const timer of held.splice(0)) schedule(timer.run, timer.delay);
            },
        };
        (window as unknown as { flashHold: FlashHold }).flashHold = hold;
        window.setTimeout = ((handler: TimerHandler, delay?: number, ...args: unknown[]) => {
            if (
                hold.on &&
                typeof handler === 'function' &&
                delay !== undefined &&
                delays.includes(delay)
            ) {
                const run = handler as (...rest: unknown[]) => unknown;
                held.push({ run: () => run(...args), delay });
                return 0;
            }
            return schedule(handler, delay, ...args);
        }) as typeof window.setTimeout;
    }, FLASH_DELAYS);
}

async function setFlashHold(page: Page, on: boolean): Promise<void> {
    await page.evaluate((hold) => {
        const flash = (window as unknown as { flashHold: FlashHold }).flashHold;
        if (hold) flash.on = true;
        else flash.release();
    }, on);
}

/** Scan, photograph the flash at its solid peak, and let it finish. */
async function scanAndShootPeak(
    page: Page,
    serial: string,
    tone: 'accepted' | 'refused',
    file: string,
): Promise<void> {
    const solid = page.locator(
        `[data-testid="scan-flash"][data-tone="${tone}"][data-step="solid"]`,
    );
    await setFlashHold(page, true);
    await wedgeScan(page, serial);
    await expect(solid).toHaveCount(1);
    await page.screenshot({ path: path.join(OUT, file) });
    expect(await solid.count(), 'the flash was gone before the shot').toBe(1);
    await setFlashHold(page, false);
}

/**
 * The «ВТК» peak, as `scanAndShootPeak`, for a flash whose colour is what the
 * case is about: the screen's own tone is read from the layer and written
 * beside the shot, so a defect's colour is recorded rather than assumed.
 */
async function scanAndShootAnyPeak(page: Page, serial: string, file: string): Promise<string> {
    const solid = page.locator('[data-testid="scan-flash"][data-step="solid"]');
    await setFlashHold(page, true);
    await wedgeScan(page, serial);
    await expect(solid).toHaveCount(1);
    await page.screenshot({ path: path.join(OUT, `${file}.png`) });
    const tone = (await solid.getAttribute('data-tone')) ?? '';
    expect(await solid.count(), 'the flash was gone before the shot').toBe(1);
    await setFlashHold(page, false);
    writeFileSync(path.join(OUT, `${file}.json`), JSON.stringify({ name: file, tone }, null, 1));
    return tone;
}

for (const viewport of EYE_VIEWPORTS) {
    for (const theme of THEMES) {
        const size = `${String(viewport.width)}x${String(viewport.height)}`;
        const name = (state: string) => `${size}-${theme}-${state}`;

        test.describe(`${size} ${theme} for the eye`, () => {
            test.use({ viewport });

            test.beforeEach(async ({ page }) => {
                await useTheme(page, theme);
            });

            test('station: the flash at its peak and the screen after it, good then bad', async ({
                page,
            }) => {
                await installFlashHold(page);
                const unanswered = await mockStation(page, {
                    station: ok(weldLive(true)),
                    scans: [ok(scanOk('0000000017')), refused(409, REFUSAL)],
                });
                await page.goto('/station/weld_1');
                await expect(page.getByTestId('station-person')).toContainText('Коваленко Олег');
                await expect(page.getByText('Наживо')).toBeAttached();

                await scanAndShootPeak(
                    page,
                    '0000000017',
                    'accepted',
                    `${name('scan-ok-peak')}.png`,
                );
                await flashGone(page);
                await expect(page.getByTestId('scan-tile')).toContainText('№ 17');
                await proveOneScreen(page, name('scan-ok-settled'), 'station-root', unanswered);

                await scanAndShootPeak(
                    page,
                    '0000000033',
                    'refused',
                    `${name('scan-refused-peak')}.png`,
                );
                await expect(page.getByTestId('scan-flash')).toContainText(REFUSAL);
                await flashGone(page);
                await expect(page.getByTestId('scan-tile')).toHaveAttribute('data-dimmed', 'true');
                await proveOneScreen(
                    page,
                    name('scan-refused-settled'),
                    'station-root',
                    unanswered,
                );
            });

            test('ВТК: the flash at its peak and the screen after it, «Готово», refused, «Брак»', async ({
                page,
            }) => {
                await installFlashHold(page);
                const unanswered = await mockStation(page, {
                    station: ok(vtkView(true)),
                    defectOptions: ok(VTK_DEFECT_OPTIONS),
                    verdicts: [
                        ok(verdictResult('0000000017', 'ok')),
                        refused(409, NOT_SOLDERED),
                        ok(verdictResult('0000000025', 'defect')),
                    ],
                });
                await vtkReady(page);
                await expect(page.getByText('Наживо')).toBeAttached();

                await scanAndShootPeak(
                    page,
                    '0000000017',
                    'accepted',
                    `${name('vtk-ok-peak')}.png`,
                );
                await flashGone(page);
                await expect(page.getByTestId('scan-tile')).toContainText('№ 17');
                await proveOneScreen(page, name('vtk-ok-settled'), 'station-root', unanswered);

                await scanAndShootPeak(
                    page,
                    '0000000052',
                    'refused',
                    `${name('vtk-refused-peak')}.png`,
                );
                await expect(page.getByTestId('scan-flash')).toContainText(NOT_SOLDERED);
                await flashGone(page);
                await expect(page.getByTestId('scan-tile')).toHaveAttribute('data-dimmed', 'true');
                await proveOneScreen(page, name('vtk-refused-settled'), 'station-root', unanswered);

                await vtkArmDefect(page);
                await scanAndShootAnyPeak(page, '0000000025', name('vtk-defect-peak'));
                await flashGone(page);
                await expect(page.getByTestId('scan-tile')).toContainText('ВТК: брак');
                await proveOneScreen(page, name('vtk-defect-settled'), 'station-root', unanswered);
            });

            test.describe('recorded', () => {
                // `video` in a group would force a worker of its own; the
                // context option records the same webm for these cases alone.
                test.use({
                    contextOptions: {
                        recordVideo: {
                            dir: path.join(HERE, '.output', 'fit-video'),
                            size: viewport,
                        },
                    },
                });

                test('station: a free table, a sign-in, a good, a bad and another good scan', async ({
                    page,
                }) => {
                    let bound = false;
                    let socket: WebSocketRoute | null = null;
                    const unanswered = await mockStation(page, {
                        station: () => ok(weldLive(bound)),
                        scans: [
                            ok(scanOk('0000000017')),
                            refused(409, REFUSAL),
                            ok(scanOk('0000000041', SAMSUNG_CARD)),
                        ],
                        onSocket: (ws) => {
                            socket = ws;
                        },
                    });
                    await page.goto('/station/weld_1');
                    await expect(
                        page.getByRole('img', { name: 'QR-код столу для входу з телефону' }),
                    ).toBeVisible();
                    await hold(1500);

                    // The phone scanned the code: the server says so on the
                    // socket and tells the table its own view has changed.
                    bound = true;
                    const ws = socket as WebSocketRoute | null;
                    if (!ws) throw new Error('the station never opened its socket');
                    ws.send(
                        JSON.stringify({
                            type: 'auth_success',
                            worker_id: '51',
                            worker_full_name: BINDING.full_name,
                        }),
                    );
                    ws.send(JSON.stringify({ type: 'topic_update', topic: 'station:weld_1' }));
                    await expect(page.getByTestId('station-person')).toContainText(
                        'Коваленко Олег',
                    );
                    await hold(1500);

                    await wedgeScan(page, '0000000017');
                    await expect(page.getByTestId('scan-tile')).toContainText('№ 17');
                    await hold(1800);

                    await wedgeScan(page, '0000000033');
                    await expect(page.getByTestId('scan-tile')).toHaveAttribute(
                        'data-dimmed',
                        'true',
                    );
                    await hold(2200);

                    await wedgeScan(page, '0000000041');
                    await expect(page.getByTestId('scan-tile')).toContainText('№ 41');
                    // The tile draws the article without its revision, which
                    // stands beside it as «рев. 01».
                    await expect(page.getByTestId('scan-tile')).toContainText(
                        'PRO-14S4P-21700-50S',
                    );
                    await hold(1800);

                    expect(unanswered, 'requests the spec did not answer').toEqual([]);
                    const video = page.video();
                    if (!video) throw new Error('the recording is off');
                    await page.close();
                    await video.saveAs(path.join(OUT, `${name('scan-video')}.webm`));
                });

                test('ВТК: a free table, a sign-in, «Готово» by scan, a refusal, «Брак» then a scan', async ({
                    page,
                }) => {
                    let bound = false;
                    let socket: WebSocketRoute | null = null;
                    const unanswered = await mockStation(page, {
                        station: () => ok(vtkView(bound)),
                        defectOptions: ok(VTK_DEFECT_OPTIONS),
                        verdicts: [
                            ok(verdictResult('0000000017', 'ok')),
                            ok(verdictResult('0000000018', 'ok')),
                            refused(409, NOT_SOLDERED),
                            ok(verdictResult('0000000025', 'defect')),
                            ok(verdictResult('0000000041', 'ok', SAMSUNG_CARD)),
                        ],
                        onSocket: (ws) => {
                            socket = ws;
                        },
                    });
                    await page.goto(`/station/${VTK_CODE}`);
                    await expect(
                        page.getByRole('img', { name: 'QR-код столу для входу з телефону' }),
                    ).toBeVisible();
                    await hold(1500);

                    bound = true;
                    const ws = socket as WebSocketRoute | null;
                    if (!ws) throw new Error('the station never opened its socket');
                    ws.send(
                        JSON.stringify({
                            type: 'auth_success',
                            worker_id: '51',
                            worker_full_name: PACKER.full_name,
                        }),
                    );
                    ws.send(JSON.stringify({ type: 'topic_update', topic: `station:${VTK_CODE}` }));
                    await expect(page.getByTestId('station-person')).toContainText(
                        PACKER.full_name,
                    );
                    await hold(1500);

                    // The tile names the pack by its label number, «№ 17» («З-12»).
                    for (const serial of ['0000000017', '0000000018']) {
                        await wedgeScan(page, serial);
                        await expect(page.getByTestId('scan-tile')).toContainText(
                            serialForPeople(serial),
                        );
                        await hold(1800);
                    }

                    await wedgeScan(page, '0000000052');
                    await expect(page.getByTestId('scan-tile')).toHaveAttribute(
                        'data-dimmed',
                        'true',
                    );
                    await hold(2200);

                    await vtkArmDefect(page);
                    await hold(1500);
                    await wedgeScan(page, '0000000025');
                    await expect(page.getByTestId('scan-tile')).toContainText('ВТК: брак');
                    await hold(2000);

                    await wedgeScan(page, '0000000041');
                    await expect(page.getByTestId('scan-tile')).toContainText('№ 41');
                    await hold(1800);

                    expect(unanswered, 'requests the spec did not answer').toEqual([]);
                    const video = page.video();
                    if (!video) throw new Error('the recording is off');
                    await page.close();
                    await video.saveAs(path.join(OUT, `${name('vtk-video')}.webm`));
                });
            });
        });
    }
}

// ── «Р-27t» (P-178): the confirm card on a short screen ──────────────────────
// The pilot tablet (SM-X200, Chrome, landscape) is 1280 CSS px wide and less
// than 700 high, how much less depends on the browser's bars: so a range.

// «Р-27w-1» (P-217 W1): on a screen lying on its side a held assembly table
// is the desk (its own cases below), so today's confirm card is met upright
// only: the 11" tablet turned, and the portrait tablet of «СК-17».
const CONFIRM_VIEWPORTS = [
    { width: 601, height: 962 },
    { width: 800, height: 1280 },
] as const;

/** A table PC off since the evening before: the strip's, the body's and the folded words. */
const PRINTER_OFF: NonNullable<StationView['printer']> = {
    label_uk: 'Принтер столу «Місце Збирання 1_1»',
    own: true,
    state: 'agent_offline',
    detail: 'Принтер столу «Місце Збирання 1_1» не друкує: ПК столу «Збирання 1_1» вимкнений або без мережі з 29.11 о 15:36. Увімкніть ПК столу і перевірте мережевий кабель - друк запрацює за хвилину.',
    short: 'Принтер: ПК вимкнений з 29.11 о 15:36',
    folded: 'ПК столу вимкнений з 29.11 о 15:36 - увімкніть ПК, друк запрацює за хвилину',
    last_seen_at: '2026-11-29T13:36:00Z',
};
const RUN_REFUSAL =
    'Принтер столу «Місце Збирання 1_1» (192.0.2.17) не відповідає на порту 9100 - перевірте живлення принтера і мережевий кабель.';
const FIT_WARNING =
    'Назва може не влізти на наклейку 58×40: у режимі «Шрифт принтера» літери різної ширини.';

const LAST_RUN: NonNullable<StationView['batch']> = {
    printed: 40,
    scanned: 12,
    refused: 0,
    waiting: 28,
    printed_at: '09:41',
    labels: Array.from({ length: 40 }, (_, i) => ({
        serial: String(2801 + i).padStart(10, '0'),
        state: i < 12 ? ('scanned' as const) : ('waiting' as const),
    })),
};

interface ConfirmCase {
    state: string;
    /** Three check rows: the card has a photo. Without one it has two. */
    photo: boolean;
    warning: boolean;
    printerOff: boolean;
    refusal: boolean;
    /** The table printed today: the last run's tiles stand under the card. */
    batch?: boolean;
}
const CONFIRM_CASES: readonly ConfirmCase[] = [
    { state: 'plain', photo: false, warning: false, printerOff: false, refusal: false },
    { state: 'pc-off', photo: false, warning: false, printerOff: true, refusal: false },
    { state: 'three-rows-warning', photo: true, warning: true, printerOff: false, refusal: false },
    { state: 'refusal', photo: true, warning: false, printerOff: false, refusal: true },
    // Past the four states of P-178 D4: everything that never gives way, at once.
    {
        state: 'mid-shift',
        photo: true,
        warning: true,
        printerOff: true,
        refusal: false,
        batch: true,
    },
    {
        state: 'all-at-once',
        photo: true,
        warning: true,
        printerOff: true,
        refusal: true,
        batch: true,
    },
];

interface ConfirmMeasure {
    checks: { scrollHeight: number; clientHeight: number } | null;
    /** What does not lie whole inside the viewport and inside every box that clips it. */
    cut: string[];
    /** Pairs of the card's parts drawn over one another. */
    overlaps: string[];
    /** Boxes of the card that scroll. */
    scrolls: string[];
    /** The printer's words as drawn, the header's strip first. */
    errand: string[];
}

/** The promises of P-178, read in the page. */
async function measureConfirm(page: Page): Promise<ConfirmMeasure> {
    return page.evaluate(() => {
        const fieldset = document.querySelector('fieldset');
        const checks = fieldset?.parentElement ?? null;
        const card = checks?.parentElement?.parentElement ?? null;
        const named = (text: string) =>
            Array.from(document.querySelectorAll('button')).filter((b) =>
                (b.textContent ?? '').startsWith(text),
            );
        // The printer's errand, in the strip and in the body: only what is drawn.
        const errand = Array.from(
            document.querySelectorAll(
                '[data-testid="printer-strip"], [data-testid="printer-not-ready"]',
            ),
        ).filter((e) => e.getBoundingClientRect().height > 0);
        const whole: Element[] = [
            ...Array.from(document.querySelectorAll('[role="checkbox"]')),
            ...Array.from(fieldset?.querySelectorAll('legend, p') ?? []),
            ...Array.from(document.querySelectorAll('[data-testid="fit-warning"]')),
            ...errand,
            ...Array.from(card?.querySelectorAll('[role="alert"], #station-quantity') ?? []),
            ...Array.from(card?.querySelectorAll('[data-testid="run-article-band"]') ?? []),
            ...named('Друкувати'),
            ...named('Ні, інший виріб'),
            ...named('−'),
            ...named('+'),
        ];
        const label = (e: Element) =>
            `${e.tagName.toLowerCase()} «${(e.textContent ?? '').trim().slice(0, 40)}»`;
        const cut: string[] = [];
        for (const element of whole) {
            const box = element.getBoundingClientRect();
            if (box.height === 0) {
                cut.push(`${label(element)} is not drawn`);
                continue;
            }
            let [left, top, right, bottom] = [0, 0, window.innerWidth, window.innerHeight];
            for (
                let parent = element.parentElement;
                parent && parent !== document.documentElement;
                parent = parent.parentElement
            ) {
                const style = getComputedStyle(parent);
                const around = parent.getBoundingClientRect();
                if (style.overflowX !== 'visible') {
                    left = Math.max(left, around.left);
                    right = Math.min(right, around.right);
                }
                if (style.overflowY !== 'visible') {
                    top = Math.max(top, around.top);
                    bottom = Math.min(bottom, around.bottom);
                }
            }
            if (
                box.left < left - 1 ||
                box.top < top - 1 ||
                box.right > right + 1 ||
                box.bottom > bottom + 1
            ) {
                cut.push(
                    `${label(element)} ${String(Math.round(box.top))}-${String(Math.round(box.bottom))} in ${String(Math.round(top))}-${String(Math.round(bottom))}`,
                );
            }
            if (element.clientWidth > 0 && element.scrollWidth > element.clientWidth + 1) {
                cut.push(`${label(element)} is wider than its box`);
            }
        }
        const overlaps: string[] = [];
        whole.forEach((a, i) => {
            for (const b of whole.slice(i + 1)) {
                if (a.contains(b) || b.contains(a)) continue;
                const [p, q] = [a.getBoundingClientRect(), b.getBoundingClientRect()];
                const wide = Math.min(p.right, q.right) - Math.max(p.left, q.left);
                const high = Math.min(p.bottom, q.bottom) - Math.max(p.top, q.top);
                if (wide > 1 && high > 1) overlaps.push(`${label(a)} × ${label(b)}`);
            }
        });
        const scrolls = [card, ...Array.from(card?.querySelectorAll('*') ?? [])]
            .filter((e): e is Element => e !== null)
            .filter(
                (e) =>
                    /auto|scroll/.test(getComputedStyle(e).overflowY) &&
                    e.scrollHeight > e.clientHeight,
            )
            .map((e) => `${label(e)} ${String(e.scrollHeight)}/${String(e.clientHeight)} px`);
        return {
            checks: checks
                ? { scrollHeight: checks.scrollHeight, clientHeight: checks.clientHeight }
                : null,
            cut,
            overlaps,
            scrolls,
            errand: errand.map((e) => (e as HTMLElement).innerText.trim()),
        };
    });
}

/** Open the station on an order's item and, for the refusal, press the print. */
async function openConfirm(page: Page, confirm: ConfirmCase): Promise<string[]> {
    const card: BatteryCard = {
        id: 7,
        name: 'PRO-8S4P-21700-EVE50E-01',
        display_name: null,
        cell_code: 'EVE50E',
        cells_series: 8,
        cells_parallel: 4,
        media: { photo: confirm.photo ? 'p1' : null, model3d: null, model3d_thumb: null },
        color: COLOR,
    };
    const view = assemblyBound();
    const unanswered = await mockStation(page, {
        station: ok({
            ...view,
            workplace: { ...view.workplace, label_uk: 'Місце Збирання 1_1' },
            cells_from: 'Samsung',
            printer: confirm.printerOff ? PRINTER_OFF : null,
            batch: confirm.batch ? LAST_RUN : null,
        }),
        orders: ok({
            mode: 'both',
            label_run_default_quantity: 10,
            orders: [
                {
                    id: 2,
                    customer: 'Замовник',
                    external_number: null,
                    due_date: null,
                    stock: null,
                    items: [
                        {
                            battery_id: 7,
                            article: card.name,
                            quantity: 21000,
                            made: 510,
                            remaining: 20490,
                            battery: card,
                            fit_warning: confirm.warning ? FIT_WARNING : null,
                        },
                    ],
                },
            ],
        }),
        run: refused(503, RUN_REFUSAL),
    });
    await page.goto('/station/asm_1');
    await page.getByRole('button', { name: /PRO-8S4P-21700-EVE50E/ }).click();
    const rows = page.getByRole('checkbox');
    await expect(rows).toHaveCount(confirm.photo ? 3 : 2);
    if (confirm.refusal) {
        for (const row of await rows.all()) await row.click();
        await page.getByRole('button', { name: 'Друкувати 10 етикеток' }).click();
        await expect(page.getByRole('alert').filter({ hasText: 'на порту 9100' })).toBeVisible();
        // The refusal is read with a row still to press: the hint is drawn too.
        await rows.first().click();
    }
    return unanswered;
}

for (const viewport of CONFIRM_VIEWPORTS) {
    const size = `${String(viewport.width)}x${String(viewport.height)}`;
    test.describe(`confirm card ${size} («Р-27t»)`, () => {
        // A tablet's browser, so its overlay scrollbars and its rounding.
        test.use({ viewport, deviceScaleFactor: 1.5, isMobile: true, hasTouch: true });

        for (const confirm of CONFIRM_CASES) {
            test(`the check rows are whole: ${confirm.state}`, async ({ page }) => {
                // Known since the upright sizes came in (23ee2cd7): at 601x962
                // everything at once needs 317 px of a 305 px body, because the
                // refusal, the quantity and "Ні, інший виріб" stand under the
                // picture's place, and the body scrolls 12 px as one box. Nothing
                // is cut and the rows stay whole. What gives way there is a design
                // decision still owed; a pass here means this mark comes off.
                test.fail(
                    size === '601x962' && confirm.state === 'all-at-once',
                    'the body overflows by 12 px upright at 601x962',
                );
                await useTheme(page, 'dark');
                const unanswered = await openConfirm(page, confirm);
                const name = `confirm-${size}-${confirm.state}`;
                const numbers = await measureConfirm(page);
                await page.screenshot({ path: path.join(OUT, `${name}.png`) });
                writeFileSync(path.join(OUT, `${name}.json`), JSON.stringify(numbers, null, 1));

                expect(unanswered, 'requests the spec did not answer').toEqual([]);
                expect(numbers.cut, 'parts that never give way, cut').toEqual([]);
                expect(numbers.overlaps, 'parts drawn over one another').toEqual([]);
                expect(numbers.scrolls, 'boxes of the card that scroll').toEqual([]);
                // One sentence, never a second short one above it.
                expect(numbers.errand).toEqual(!confirm.printerOff ? [] : [PRINTER_OFF.folded]);
                if (!numbers.checks) throw new Error('the checks area is missing');
                expect(numbers.checks.scrollHeight).toBeLessThanOrEqual(
                    numbers.checks.clientHeight,
                );
            });
        }
    });
}

/*
 * «Р-27w-1» (P-217 W11): the assembly desk, the frame of a held assembly
 * table on a screen lying on its side. Each of its fourteen states is proven
 * at every landscape size of VIEWPORTS in both themes: nothing scrolls,
 * nothing is cut, no text under 18 px, no target under 48 px, at most one
 * filled button. At 962×601 in the light theme each state is also saved for
 * the eye into DESK_SHOTS_DIR, numbered in the order of the pictures.
 */

const DESK_SHOTS = process.env.DESK_SHOTS_DIR?.trim() || path.join(OUT, 'desk');
mkdirSync(DESK_SHOTS, { recursive: true });

const DESK_DAY: NonNullable<StationView['day']> = {
    percent: null,
    runs: [],
    remaining: null,
    norm_missing: true,
    norm: null,
    done: null,
    article: null,
    tempo_seconds: null,
    assembled: 1110,
};

const LONG_NAME = 'Новохатська-Костянтинопольська Олександра-Вікторія';

/** The held assembly table as the desk meets it: a break ahead, the day so far. */
const deskView = (over: Partial<StationView> = {}): StationView => {
    const view = assemblyBound();
    return {
        ...view,
        workplace: { ...view.workplace, label_uk: 'Місце Збирання 1_1' },
        cells_from: 'Samsung',
        day: DESK_DAY,
        next_break: {
            name: 'Обід',
            starts: '2026-12-17T12:00:00+02:00',
            ends: '2026-12-17T12:30:00+02:00',
            minutes_left: 38,
            now: false,
        },
        ...over,
    };
};

const CUSTOMERS = ['Замовник 1', 'Склад', 'Замовник 2', 'Замовник 3', 'Замовник 4'];

/** `count` orders of one item each, the two articles in turn; `printed` of them fully printed. */
function deskOrders(count: number, printed = 0): StationOrder[] {
    return Array.from({ length: count }, (_, i) => {
        const card = i % 2 === 0 ? CARD : SAMSUNG_CARD;
        const quantity = 500 + i * 250;
        const done = i >= count - printed;
        return {
            id: 2 + i,
            customer: CUSTOMERS[i % CUSTOMERS.length] ?? 'Замовник',
            external_number: null,
            due_date: '2026-12-31',
            stock: null,
            items: [
                {
                    battery_id: card.id,
                    article: card.name,
                    quantity,
                    made: done ? quantity : 120 + i * 10,
                    remaining: done ? 0 : quantity - 120 - i * 10,
                    battery: card,
                    fit_warning: null,
                },
            ],
        };
    });
}

const ordersOf = (orders: StationOrder[]): Answer =>
    ok({ mode: 'both', label_run_default_quantity: 10, orders });

const DESK_REASONS = ok({
    reasons: [
        { id: 1, code: 'Пошкоджений корпус' },
        { id: 2, code: 'Погана пайка' },
        { id: 3, code: 'Невірна полярність' },
        { id: 4, code: 'Брак комірки' },
        { id: 5, code: 'Обрив провідника' },
        { id: 6, code: 'Інше' },
    ],
    stages: ['Збірка', 'Зварювання', 'Паяння', 'ВТК'],
});

/** A whole day at one table, newest first, and a little at another. */
function dayFeed(): StationDayFeed {
    const at = (hm: string) => `2026-12-17T${hm}:00+02:00`;
    const row = (over: Partial<StationDayFeed['rows'][number]>) => ({
        at: at('11:52'),
        until: null,
        kind: 'run' as const,
        table_code: 'asm_1',
        other_table: false,
        count: null,
        article: null,
        battery_name: null,
        first_number: null,
        last_number: null,
        reason: null,
        ...over,
    });
    return {
        seat_id: BINDING.seat_id,
        person_id: BINDING.worker_id,
        has_more: true,
        rows: [
            row({ at: at('11:52'), kind: 'scans', count: 14, article: CARD.name }),
            row({
                at: at('11:40'),
                kind: 'run',
                count: 20,
                article: CARD.name,
                first_number: '0000002873',
                last_number: '0000002892',
            }),
            row({
                at: at('11:31'),
                kind: 'defect',
                first_number: '0000002808',
                reason: 'Пошкоджений корпус',
            }),
            row({ at: at('10:15'), until: at('10:30'), kind: 'break' }),
            row({
                at: at('09:58'),
                kind: 'scans',
                count: 6,
                article: SAMSUNG_CARD.name,
                other_table: true,
                table_code: 'asm_2',
            }),
            row({ at: at('09:40'), kind: 'seat_out', table_code: 'asm_2', other_table: true }),
            row({ at: at('08:02'), kind: 'seat_in' }),
            row({ at: at('08:00'), kind: 'seat_in', table_code: 'asm_2', other_table: true }),
        ],
    };
}

/** A run of 40 labels with 12 out of the printer and one in hand; stopped when asked. */
function deskRun(stopped: boolean): LabelRunView {
    const states = Array.from({ length: 40 }, (_, i) =>
        i < 12 ? 'printed' : i === 12 && !stopped ? 'sent' : 'queued',
    );
    return makeLabelRun(states, {
        run_id: 601,
        workplace_code: 'asm_1',
        workplace_label: 'Місце Збирання 1_1',
        battery_id: CARD.id,
        battery_name: CARD.name,
        order_id: 2,
        ...(stopped
            ? {
                  state: 'stopped',
                  stop_detail: RUN_REFUSAL,
              }
            : {}),
    });
}

interface DeskMeasure {
    /** Boxes in the desk whose content is taller or wider than they are. */
    scrolls: string[];
    /** Parts not whole inside every box that clips them, and text cut by an ellipsis. */
    cut: string[];
    /** Text drawn under 18 px. */
    small: string[];
    /** Things to press under 48 px either way. */
    thin: string[];
    /** Filled buttons; the order rows wear their article's colour and do not count. */
    filled: string[];
}

/** The promises of P-217 W3 and W11, read in the page. */
async function measureDesk(page: Page): Promise<DeskMeasure> {
    return page.evaluate(() => {
        const desk = document.querySelector('[data-testid="station-desk"]');
        const out: DeskMeasure = { scrolls: [], cut: [], small: [], thin: [], filled: [] };
        if (!desk) {
            out.cut.push('the desk is missing');
            return out;
        }
        const label = (element: Element) =>
            `${element.tagName.toLowerCase()} «${(element.textContent ?? '').trim().slice(0, 40)}»`;
        const shown = (element: Element) => {
            const rect = element.getBoundingClientRect();
            if (rect.width < 2 || rect.height < 2) return false;
            for (let at: Element | null = element; at; at = at.parentElement) {
                const style = getComputedStyle(at);
                if (style.display === 'none' || style.visibility === 'hidden') return false;
            }
            return true;
        };
        for (const element of Array.from(desk.querySelectorAll('*'))) {
            if (!shown(element)) continue;
            const style = getComputedStyle(element);
            const rect = element.getBoundingClientRect();
            const html = element as HTMLElement;
            if (
                ['auto', 'scroll'].includes(style.overflowY) &&
                html.scrollHeight > html.clientHeight + 1
            ) {
                out.scrolls.push(label(element));
            }
            // Text that ends in «…»: one line wider than its box, or more
            // lines than its clamp. (A one-line box is measured across only,
            // and a clamp by whole lines: a descender or an accent past the
            // line box is drawn, not cut.)
            if (style.textOverflow === 'ellipsis' && html.scrollWidth > html.clientWidth + 1) {
                out.cut.push(`${label(element)} ellipsis`);
            }
            const line = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.2;
            if (
                style.webkitLineClamp !== 'none' &&
                html.scrollHeight > html.clientHeight + line / 2
            ) {
                out.cut.push(
                    `${label(element)} clamped by ${html.scrollHeight - html.clientHeight}px`,
                );
            }
            for (
                let parent = element.parentElement;
                parent && parent !== desk.parentElement;
                parent = parent.parentElement
            ) {
                const around = getComputedStyle(parent);
                if (around.overflowX === 'visible' && around.overflowY === 'visible') continue;
                const box = parent.getBoundingClientRect();
                const outsideX =
                    around.overflowX !== 'visible' &&
                    (rect.left < box.left - 1 || rect.right > box.right + 1);
                const outsideY =
                    around.overflowY !== 'visible' &&
                    (rect.top < box.top - 1 || rect.bottom > box.bottom + 1);
                if (outsideX || outsideY) {
                    out.cut.push(`${label(element)} outside ${label(parent)}`);
                    break;
                }
            }
            const text = Array.from(element.childNodes).some(
                (node) => node.nodeType === Node.TEXT_NODE && (node.textContent ?? '').trim(),
            );
            if (text && element.closest('svg') === null && parseFloat(style.fontSize) < 17.5) {
                out.small.push(`${label(element)} ${style.fontSize}`);
            }
            if (
                element.matches(
                    'button, a[href], input, select, textarea, [role="button"], [role="checkbox"]',
                ) &&
                (rect.width < 47.5 || rect.height < 47.5)
            ) {
                out.thin.push(
                    `${label(element)} ${String(Math.round(rect.width))}×${String(Math.round(rect.height))}`,
                );
            }
            if (element.matches('[data-filled]:not([data-tint])')) out.filled.push(label(element));
        }
        return out;
    });
}

interface DeskState {
    /** The order of the pictures, for the file's number. */
    n: number;
    state: string;
    mock: () => StationCase;
    /** What the person does after the screen opens, and what proves they got there. */
    reach: (page: Page) => Promise<void>;
    /** Done after the routes are mocked, before the page opens. */
    before?: (page: Page) => Promise<void>;
}

const deskReady = async (page: Page) => {
    await expect(page.getByTestId('station-desk')).toBeVisible();
    await expect(page.getByTestId('station-person')).toBeVisible();
};

/** «Р-27w-1»: the articles on the plant's battery cards on 16.12.2026, by maker. */
const PLANT_ARTICLES: readonly { name: string; maker: string; cell: string }[] = [
    ...['3S6P', '5S1P', '6S3P', '6S4P', '6S5P', '6S6P', '8S3P', '8S4P'].map((pack) => ({
        name: `PRO-${pack}-21700-50S-01`,
        maker: '50S',
        cell: '50S',
    })),
    { name: 'PRO-6S3P-21700-50S-02', maker: '50S', cell: '50S' },
    ...['2S4P', '3S9P', '6S3P', '8S3P', '8S4P'].map((pack) => ({
        name: `PRO-${pack}-21700-EVE50E-01`,
        maker: 'EVE',
        cell: 'EVE50E',
    })),
    { name: 'PRO-3S4P-21700-EVE50PL-01', maker: 'EVE', cell: 'EVE50PL' },
    { name: 'PRO-6S3P-21700-EVE50E-01 (стрлк)', maker: 'EVE', cell: 'EVE50E' },
];

function stationArticle(article: (typeof PLANT_ARTICLES)[number], index: number) {
    return {
        id: String(500 + index),
        name: article.name,
        norm: 40,
        weight: '2.9',
        manufacturer: article.maker,
        cell_code: article.cell,
        display_name: null,
        norm_weld: null,
    };
}

const DESK_STATES: readonly DeskState[] = [
    {
        n: 1,
        state: 'orders-3',
        mock: () => ({ station: ok(deskView()), orders: ordersOf(deskOrders(3)) }),
        reach: async (page) => {
            await expect(
                page.getByRole('list', { name: 'Замовлення в роботі' }).getByRole('listitem'),
            ).toHaveCount(3);
        },
    },
    {
        n: 2,
        state: 'orders-8',
        mock: () => ({ station: ok(deskView()), orders: ordersOf(deskOrders(8, 1)) }),
        reach: async (page) => {
            await expect(page.getByRole('button', { name: /^Ще \d+ замовлен/ })).toBeVisible();
        },
    },
    {
        n: 3,
        state: 'product',
        mock: () => ({ station: ok(deskView()), orders: ordersOf(deskOrders(3)) }),
        reach: async (page) => {
            await page
                .getByRole('list', { name: 'Замовлення в роботі' })
                .getByRole('button')
                .first()
                .click();
            await expect(page.getByRole('checkbox')).toHaveCount(3);
        },
    },
    {
        n: 4,
        state: 'products',
        mock: () => ({ station: ok(deskView()), orders: ordersOf(deskOrders(3)) }),
        reach: async (page) => {
            await page.getByRole('button', { name: 'За виробом' }).click();
            await expect(page.getByRole('heading', { name: 'Оберіть виріб' })).toBeVisible();
        },
    },
    {
        // The plant's sixteen articles of 16.12.2026, nine of one maker and
        // seven of the other: each maker in its own column, every article on
        // one line (picture 04 of «Экраны до и после»).
        n: 15,
        state: 'products-16',
        mock: () => ({
            station: ok(deskView()),
            orders: ordersOf(deskOrders(3)),
            batteries: ok(PLANT_ARTICLES.map(stationArticle)),
        }),
        reach: async (page) => {
            await page.getByRole('button', { name: 'За виробом' }).click();
            await expect(page.getByRole('heading', { name: 'Оберіть виріб' })).toBeVisible();
            await expect(page.getByText('Комірки 50S')).toBeVisible();
            await expect(page.getByText('Комірки EVE')).toBeVisible();
        },
    },
    {
        n: 5,
        state: 'after-print',
        mock: () => ({
            // The page opened after the print: the batch is the server's, the
            // article is the table's last.
            station: ok(
                deskView({
                    batch: LAST_RUN,
                    table_last_battery: {
                        id: CARD.id,
                        name: CARD.name,
                        display_name: null,
                        at: '2026-12-17T09:41:00+02:00',
                    },
                }),
            ),
            orders: ordersOf(deskOrders(3)),
        }),
        reach: async (page) => {
            await expect(page.getByRole('button', { name: 'Друкувати ще' })).toBeVisible();
        },
    },
    {
        n: 6,
        state: 'run',
        mock: () => ({
            station: ok(deskView()),
            orders: ordersOf(deskOrders(3)),
            tableRun: deskRun(false),
        }),
        reach: async (page) => {
            await expect(page.getByRole('region', { name: 'Друк наклейок' })).toBeVisible();
        },
    },
    {
        n: 7,
        state: 'run-stopped',
        mock: () => ({
            station: ok(deskView()),
            orders: ordersOf(deskOrders(3)),
            tableRun: deskRun(true),
        }),
        reach: async (page) => {
            await expect(page.getByRole('region', { name: 'Друк наклейок' })).toBeVisible();
        },
    },
    {
        n: 8,
        state: 'defect-1',
        mock: () => ({
            station: ok(deskView()),
            orders: ordersOf(deskOrders(3)),
            defectOptions: DESK_REASONS,
        }),
        reach: async (page) => {
            await page.getByRole('button', { name: 'Брак', exact: true }).click();
            await expect(page.getByText('Відскануйте етикетку бракованого виробу')).toBeVisible();
        },
    },
    {
        n: 9,
        state: 'defect-2',
        mock: () => ({
            station: ok(deskView()),
            orders: ordersOf(deskOrders(3)),
            defectOptions: DESK_REASONS,
        }),
        reach: async (page) => {
            await page.getByRole('button', { name: 'Брак', exact: true }).click();
            await page.getByRole('button', { name: 'Ввести номер' }).click();
            await page.getByLabel('Номер етикетки').fill('2808');
            await page.getByRole('button', { name: 'Далі' }).click();
            await page.getByRole('button', { name: 'Пошкоджений корпус', exact: true }).click();
            await expect(
                page.getByRole('button', { name: 'Пошкоджений корпус', exact: true }),
            ).toHaveAttribute('aria-pressed', 'true');
        },
    },
    {
        n: 10,
        state: 'day',
        mock: () => ({
            station: ok(deskView()),
            orders: ordersOf(deskOrders(3)),
            day: ok(dayFeed()),
        }),
        reach: async (page) => {
            await page.getByRole('button', { name: 'Мій день' }).click();
            await expect(page.getByRole('list', { name: 'Мій день' })).toBeVisible();
        },
    },
    {
        n: 11,
        state: 'day-empty',
        mock: () => ({
            station: ok(deskView({ day: { ...DESK_DAY, assembled: 0 } })),
            orders: ordersOf(deskOrders(3)),
        }),
        reach: async (page) => {
            await page.getByRole('button', { name: 'Мій день' }).click();
            await expect(page.getByRole('heading', { name: 'Мій день' })).toBeVisible();
            await expect(page.getByText('Сьогодні ще нічого не зроблено').first()).toBeVisible();
        },
    },
    {
        n: 12,
        state: 'printer-fault',
        mock: () => ({
            station: ok(deskView({ printer: PRINTER_OFF })),
            orders: ordersOf(deskOrders(3)),
        }),
        reach: async (page) => {
            await expect(page.getByTestId('printer-strip')).toHaveText(PRINTER_OFF.folded ?? '');
        },
    },
    {
        n: 13,
        state: 'server-silent',
        mock: () => ({ station: ok(deskView()), orders: ordersOf(deskOrders(3)) }),
        before: async (page) => {
            // The server stops answering: the beat and the scan go nowhere.
            await page.route(
                (url) =>
                    url.pathname.endsWith('/pc-beat') || url.pathname === '/api/v1/production/scan',
                (route) => route.abort('internetdisconnected'),
            );
        },
        reach: async (page) => {
            await wedgeScan(page, '0000014430');
            await expect(page.getByTestId('desk-notice')).toContainText('Черга: 1');
        },
    },
    {
        n: 14,
        state: 'long-name',
        mock: () => ({
            station: ok(
                deskView({
                    binding: { ...BINDING, full_name: LONG_NAME, post_label: 'Збиральник' },
                }),
            ),
            orders: ordersOf(deskOrders(3)),
        }),
        reach: async (page) => {
            await expect(page.getByTestId('station-person')).toContainText('Олександра-Вікторія');
        },
    },
];

for (const viewport of VIEWPORTS.filter((v) => v.width > v.height)) {
    for (const theme of THEMES) {
        const size = `${String(viewport.width)}x${String(viewport.height)}`;

        test.describe(`desk ${size} ${theme} («Р-27w-1»)`, () => {
            test.use({ viewport });

            test.beforeEach(async ({ page }) => {
                await useTheme(page, theme);
            });

            for (const desk of DESK_STATES) {
                test(`the desk: ${desk.state}`, async ({ page }) => {
                    const unanswered = await mockStation(page, desk.mock());
                    await desk.before?.(page);
                    await page.goto('/station/asm_1');
                    await deskReady(page);
                    await desk.reach(page);
                    await flashGone(page);

                    const numbers = await measureDesk(page);
                    const name = `${size}-${theme}-desk-${desk.state}`;
                    writeFileSync(
                        path.join(OUT, `${name}-desk.json`),
                        JSON.stringify(numbers, null, 1),
                    );
                    if (size === '962x601' && theme === 'light') {
                        const n = String(desk.n).padStart(2, '0');
                        await page.screenshot({
                            path: path.join(DESK_SHOTS, `${n}-${desk.state}.png`),
                        });
                    }
                    await proveOneScreen(page, name, 'station-root', unanswered);

                    expect(numbers.scrolls, 'boxes that scroll').toEqual([]);
                    expect(numbers.cut, 'parts cut').toEqual([]);
                    expect(numbers.small, 'text under 18 px').toEqual([]);
                    expect(numbers.thin, 'targets under 48 px').toEqual([]);
                    expect(numbers.filled.length, numbers.filled.join(', ')).toBeLessThanOrEqual(1);
                });
            }
        });
    }
}
