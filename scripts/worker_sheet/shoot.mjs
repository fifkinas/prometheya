// The picture of the workers' sheet («ПГ-5», P-173 G7): a real screenshot of a
// free assembly table at the tablet's size, 1280×800, light theme, with the
// table's PC enrolled and silent, plus the measured boxes of the four elements
// the sheet's numbered marks point at.
//
// Runs against a stand seeded by stand_seed.py (its own Postgres, Redis,
// backend and the Vite dev server) -- never against the plant or the local
// app. From the repo root:
//
//     node scripts/worker_sheet/shoot.mjs <stand-url> <tablet-password>
//
// Writes scripts/worker_sheet/free-table-<code>.png and .json per pilot table. Refuses when
// the strip «Принтер: ПК вимкнений з …» is not on the screen: the sheet's
// picture must show it, and it is never painted in.
import { writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..');
const require = createRequire(path.join(ROOT, 'Frontend', 'package.json'));
const { chromium } = require('@playwright/test');

const [base, password] = process.argv.slice(2);
if (!base || !password) {
    console.error('usage: node scripts/worker_sheet/shoot.mjs <stand-url> <tablet-password>');
    process.exit(1);
}
// code -> the table's name, as stand_seed.py writes it and the plant calls it.
const TABLES = { a1_0: 'Місце Збирання 1_0', a1_1: 'Місце Збирання 1_1' };
const VIEWPORT = { width: 1280, height: 800 };

const browser = await chromium.launch();
try {
    const context = await browser.newContext({
        viewport: VIEWPORT,
        deviceScaleFactor: 2,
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
    for (const TABLE of Object.keys(TABLES)) {
        // Each table is unlocked the brigadier's way, from no kiosk cookie.
        await context.clearCookies();
        const page = await context.newPage();
        await page.goto(`${base}/station/${TABLE}`);
        await page.getByLabel('Пароль планшета').fill(password);
        await page.getByRole('button', { name: 'Розблокувати' }).click();

        const header = page.locator('header');
        const free = header.getByText('Стіл вільний', { exact: true });
        const strip = page.getByTestId('printer-strip');
        // «Наживо» is the green dot's screen-reader name, not a visible word: the
        // mark points at the status box that holds the dot.
        const live = header.getByRole('status').filter({ hasText: 'Наживо' });
        await free.waitFor({ timeout: 30_000 });
        await live.waitFor({ timeout: 30_000 });
        try {
            await strip.waitFor({ timeout: 30_000 });
        } catch {
            console.error('the strip «Принтер: …» is not on the free table; no picture taken');
            process.exit(2);
        }
        const stripText = (await strip.innerText()).trim();
        if (!stripText.startsWith('Принтер: ПК вимкнений з ')) {
            console.error(`the strip reads «${stripText}», not «Принтер: ПК вимкнений з …»`);
            process.exit(2);
        }
        // The code redraws every 30 s; wait for the drawn symbol (the largest
        // picture in the work area), then let fonts settle.
        await page.locator('main svg').first().waitFor({ timeout: 30_000 });
        const svgs = await page.locator('main svg').all();
        let code = svgs[0];
        let area = 0;
        for (const svg of svgs) {
            const b = await svg.boundingBox();
            if (b && b.width * b.height > area) {
                area = b.width * b.height;
                code = svg;
            }
        }
        await page.evaluate(() => document.fonts.ready);
        await page.waitForTimeout(800);

        const box = async (locator) => {
            const b = await locator.boundingBox();
            if (!b) throw new Error('an element of the picture has no box');
            return { x: b.x, y: b.y, width: b.width, height: b.height };
        };
        const name = header.getByText(TABLES[TABLE], { exact: true }).first();
        const marks = {
            1: [await box(name), await box(free)],
            2: [await box(code)],
            3: [await box(strip)],
            4: [await box(live)],
        };
        await page.screenshot({ path: path.join(HERE, `free-table-${TABLE}.png`) });
        writeFileSync(
            path.join(HERE, `free-table-${TABLE}.json`),
            `${JSON.stringify({ viewport: VIEWPORT, strip: stripText, marks }, null, 2)}\n`,
        );
        console.log(`free-table-${TABLE}.png: strip «${stripText}»`);
        await page.close();
    }
} finally {
    await browser.close();
}
