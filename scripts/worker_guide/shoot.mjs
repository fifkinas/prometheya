// The real screens of «Допомога за столом» («ПГ-5b», P-174 D8): four
// screenshots of the station at the tablet's size, 1280×800, light theme --
// taken from the app, never drawn.
//
//   stand-free-table.png    a free table: its name, «Стіл вільний», the code
//   stand-login-code.png    the code's tile alone
//   stand-scanner-check.png the answer to the check code 0000000000
//   stand-last-scan.png     the tile after a scan, credited to the seated person
//
// Runs against a stand seeded by stand_seed.py: its own Postgres, Redis and
// backend, and the Vite dev server pointed at that backend with
// VITE_PROXY_TARGET -- never against the plant. From the repo root:
//
//     node scripts/worker_guide/shoot.mjs <stand-url> <tablet-password> <battery-id> <out-dir>
//
// then `python scripts/worker_guide/to_webp.py <out-dir>` writes the pictures
// into Frontend/src/features/guide/pictures/, blurring the table's login code
// by the boxes this writes to `boxes.json`: a code in a picture on the paper
// must not scan -- it is the stand's, dead, and the paper's own two codes are
// the ones to scan. Refuses when a screen does not
// say what its step quotes: a picture that disagrees with its line is worse
// than none.
import { mkdirSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..');
const require = createRequire(path.join(ROOT, 'Frontend', 'package.json'));
const { chromium } = require('@playwright/test');

const [base, password, batteryId, outDir] = process.argv.slice(2);
if (!base || !password || !batteryId || !outDir) {
    console.error('usage: node scripts/worker_guide/shoot.mjs <stand-url> <tablet-password> <battery-id> <out-dir>');
    process.exit(1);
}
mkdirSync(outDir, { recursive: true });
const FREE = 'a1_0';
const SEATED = 'a1_1';
const CHECK_CODE = '0000000000';

function refuse(message) {
    console.error(message);
    process.exit(2);
}

async function unlocked(context, code) {
    await context.clearCookies();
    const page = await context.newPage();
    await page.goto(`${base}/station/${code}`);
    await page.getByLabel('Пароль планшета').fill(password);
    await page.getByRole('button', { name: 'Розблокувати' }).click();
    await page.locator('header').getByRole('status').filter({ hasText: 'Наживо' }).waitFor({ timeout: 30_000 });
    return page;
}

// A keyboard-wedge scanner: the digits, then Enter, well inside its key gap.
async function wedgeScan(page, serial) {
    await page.keyboard.type(serial);
    await page.keyboard.press('Enter');
}

async function settle(page) {
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(800);
}

const browser = await chromium.launch();
try {
    const context = await browser.newContext({
        viewport: { width: 1280, height: 800 },
        deviceScaleFactor: 1.25,
        locale: 'uk-UA',
        timezoneId: 'Europe/Kyiv',
        colorScheme: 'light',
        serviceWorkers: 'block',
    });
    await context.addInitScript(() => {
        try {
            window.localStorage.setItem('prometheya-theme', 'light');
        } catch {
            // A page without storage still follows the emulated scheme.
        }
    });

    // The free table and its code.
    const free = await unlocked(context, FREE);
    try {
        await free.locator('header').getByText('Стіл вільний', { exact: true }).waitFor({ timeout: 30_000 });
    } catch {
        refuse('the free table does not say «Стіл вільний»; no picture taken');
    }
    await free.getByTestId('login-symbol').first().waitFor({ timeout: 30_000 });
    await settle(free);
    await free.screenshot({ path: path.join(outDir, 'stand-free-table.png') });
    const tile = free.locator('section[aria-label]').filter({ has: free.getByTestId('login-symbol') }).first();
    await tile.screenshot({ path: path.join(outDir, 'stand-login-code.png') });
    const symbol = await free.getByTestId('login-symbol').first().boundingBox();
    const tileBox = await tile.boundingBox();
    if (!symbol || !tileBox) refuse('the login code has no box');
    const scale = 1.25;
    const px = (box, dx = 0, dy = 0) => [box.x - dx, box.y - dy, box.width, box.height].map((v) => Math.round(v * scale));
    const boxes = {
        'stand-free-table.png': [px(symbol)],
        'stand-login-code.png': [px(symbol, tileBox.x, tileBox.y)],
    };
    writeFileSync(path.join(outDir, 'boxes.json'), JSON.stringify(boxes, null, 2) + '\n');

    // The scanner's check: the printer's test label, nothing recorded.
    await wedgeScan(free, CHECK_CODE);
    try {
        await free.getByText('Сканер працює', { exact: true }).first().waitFor({ timeout: 10_000 });
    } catch {
        refuse('the check code was not answered «Сканер працює»; no picture taken');
    }
    await free.waitForTimeout(400);
    await free.screenshot({ path: path.join(outDir, 'stand-scanner-check.png') });
    await free.close();

    // A scan at the seated table: a blank minted through the station's own
    // route (the kiosk cookie), then read by the "scanner".
    const seated = await unlocked(context, SEATED);
    const minted = await seated.request.post(`${base}/api/v1/production/units`, {
        data: { workplace_code: SEATED, battery_id: Number(batteryId), quantity: 1 },
    });
    if (minted.status() !== 200) refuse(`minting answered ${minted.status()}: ${await minted.text()}`);
    const serial = (await minted.json()).data.units[0].serial;
    await seated.waitForTimeout(1500);
    await wedgeScan(seated, serial);
    const last = seated.getByRole('status').filter({ hasText: 'Останнє сканування' });
    try {
        await last.getByText(/Зараховано/).first().waitFor({ timeout: 15_000 });
    } catch {
        refuse(`the scan of ${serial} was not credited on the tile; no picture taken`);
    }
    // The serial takes the answer's tone for a second, then returns to ink.
    await seated.waitForTimeout(2500);
    await settle(seated);
    await seated.screenshot({ path: path.join(outDir, 'stand-last-scan.png') });
    console.log(`four screens in ${outDir}; the scan was ${serial}`);
} finally {
    await browser.close();
}
