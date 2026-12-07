// Print the paper of «Допомога за столом» («ПГ-5b», P-174 D7) to
// docs/worker-guide/dopomoha-za-stolom.pdf: three A4 pages drawn by the app's
// own `/help/print`, so the paper says what the screens say.
//
// From the repo root, after `npm run build` in Frontend/:
//
//     node scripts/worker_guide/build.mjs
//
// The page puts the phone's help QR at the address it was opened on and takes
// none from the URL (a crafted link must not reroute a code workers are taught
// to scan). So the page is opened AT the plant's public address, and every
// request to it is answered here from Frontend/dist -- nothing goes to the
// network, and nothing to the plant. The build fails unless the PDF has
// exactly three pages.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..');
const DIST = path.join(ROOT, 'Frontend', 'dist');
const OUT = path.join(ROOT, 'docs', 'worker-guide', 'dopomoha-za-stolom.pdf');
// The plant's public address, the one its phones open (docs/https-runbook.md).
const ORIGIN = 'https://svarog.net.ua';
const require = createRequire(path.join(ROOT, 'Frontend', 'package.json'));
const { chromium } = require('@playwright/test');

const TYPES = {
    '.html': 'text/html; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.json': 'application/json',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.webp': 'image/webp',
    '.woff2': 'font/woff2',
    '.ico': 'image/x-icon',
    '.webmanifest': 'application/manifest+json',
};

if (!existsSync(path.join(DIST, 'index.html'))) {
    console.error('Frontend/dist has no index.html -- run `npm run build` in Frontend/ first');
    process.exit(1);
}

const browser = await chromium.launch();
try {
    const context = await browser.newContext({
        viewport: { width: 1000, height: 1400 },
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
    await context.route('**/*', async (route) => {
        const url = new URL(route.request().url());
        if (url.origin !== ORIGIN) return route.abort();
        // The paper asks the server nothing; anything that does is told so.
        if (url.pathname.startsWith('/api/') || url.pathname === '/ws') {
            return route.fulfill({ status: 404, contentType: 'application/json', body: '{"detail":"stand"}' });
        }
        let file = path.join(DIST, decodeURIComponent(url.pathname));
        if (!file.startsWith(DIST) || !existsSync(file) || !path.extname(file)) file = path.join(DIST, 'index.html');
        return route.fulfill({
            status: 200,
            contentType: TYPES[path.extname(file)] ?? 'application/octet-stream',
            body: readFileSync(file),
        });
    });
    const page = await context.newPage();
    await page.goto(`${ORIGIN}/help/print`);
    await page.locator('.guide-print-page').nth(2).waitFor({ timeout: 30_000 });
    await page.evaluate(() => document.fonts.ready);
    await page.waitForFunction(() => [...document.images].every((img) => img.complete && img.naturalWidth > 0));
    const pdf = await page.pdf({ format: 'A4', printBackground: true, preferCSSPageSize: true });
    const pages = (pdf.toString('latin1').match(/\/Type\s*\/Page[^s]/g) ?? []).length;
    if (pages !== 3) {
        console.error(`the paper came out ${pages} pages, not three -- a page overflows`);
        process.exit(2);
    }
    mkdirSync(path.dirname(OUT), { recursive: true });
    writeFileSync(OUT, pdf);
    console.log(`${path.relative(ROOT, OUT)}: 3 pages, ${pdf.length} bytes, QR to ${ORIGIN}/help`);
} finally {
    await browser.close();
}
