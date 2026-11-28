// Build the workers' sheet «Початок зміни за столом» («ПГ-5», plan P-173 G11):
// one A4 PDF of two pages per pilot table, from the one source sheet.html.
//
// From the repo root, with Frontend/node_modules installed (Playwright prints
// the PDF, qrcode.react draws the check code -- both already dependencies):
//
//     node scripts/worker_sheet/build.mjs [--date DD.MM.YYYY]
//
// Writes docs/worker-sheets/pochatok-zminy-<code>.pdf for every table in
// TABLES. The names are the screen's own: the table's `label_uk` and the PC's
// name as `pc_name` gives it (the name set in «Пристрої», else the hostname).
// A PC renamed in «Пристрої» means one edit below, a rebuild and a reprint.
//
// When a side does not fit its page, what gives way follows G8: side 2 folds
// the three printing rows into one; side 1 shrinks the picture to 60 mm. The
// sizes of the steps, the check code and the wording never give way -- if a
// side still does not fit, the build fails and names it.
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..');
const require = createRequire(path.join(ROOT, 'Frontend', 'package.json'));
const { chromium } = require('@playwright/test');
const { createElement } = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { QRCodeSVG } = require('qrcode.react');

// code -> the table's name and its PC's name, as the screen says them (27.11.2026).
// `sticker`: the box carries «ПК столу · …» («ПГ-4»).
const TABLES = [
    { code: 'a1_0', table: 'Місце Збирання 1_0', pc: 'station-1', sticker: true },
    { code: 'a1_1', table: 'Місце Збирання 1_1', pc: 'Збирання 1_1', sticker: true },
];
// The printer's own test label: «Сканер працює» at any table, nothing recorded.
const CHECK_CODE = '0000000000';
const OUT_DIR = path.join(ROOT, 'docs', 'worker-sheets');

const args = process.argv.slice(2);
const dateArg = args.includes('--date') ? args[args.indexOf('--date') + 1] : null;
if (dateArg !== null && !/^\d{2}\.\d{2}\.\d{4}$/.test(dateArg ?? '')) {
    console.error('--date takes DD.MM.YYYY');
    process.exit(1);
}
// `--html-dir <dir>`: also write each filled sheet as HTML, for a look in a browser.
const htmlDir = args.includes('--html-dir') ? args[args.indexOf('--html-dir') + 1] : null;
const DATE =
    dateArg ??
    new Intl.DateTimeFormat('uk-UA', {
        timeZone: 'Europe/Kyiv',
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
    }).format(new Date());

const escapeHtml = (text) =>
    text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

/** The app's own two faces (Frontend/src/index.css), embedded so the PDF needs no server. */
function fontFaces() {
    const face = (family, file, extra = '') => {
        const data = readFileSync(path.join(ROOT, 'Frontend', 'public', 'fonts', file)).toString('base64');
        return `@font-face { font-family: '${family}'; src: url(data:font/woff2;base64,${data}) format('woff2'); font-weight: 100 700; font-stretch: 75% 100%; font-style: normal;${extra} }`;
    };
    return [
        face('IBM Plex Sans', 'IBMPlexSans-Variable.woff2'),
        face('Prometheya Apostrophe', 'PrometheyaApostrophe-Variable.woff2', ' unicode-range: U+02BC;'),
    ].join('\n');
}

/** G4: the check code, error correction M, four modules of quiet zone. */
function checkCode() {
    return renderToStaticMarkup(
        createElement(QRCodeSVG, {
            value: CHECK_CODE,
            level: 'M',
            marginSize: 4,
            size: 256,
            bgColor: '#ffffff',
            fgColor: '#000000',
            title: CHECK_CODE,
        }),
    );
}

/**
 * G7: the screenshot shoot.mjs took on the stand, and four numbered marks
 * placed from the elements' measured boxes. The marks sit in a white band
 * above and left of the screen, joined to an outline of their element; mark 2
 * sits on the code itself, which also keeps the stale code in the picture
 * from being read by the table's scanner instead of the check code.
 */
function picture(code) {
    const png = readFileSync(path.join(HERE, `free-table-${code}.png`)).toString('base64');
    const { viewport, marks } = JSON.parse(
        readFileSync(path.join(HERE, `free-table-${code}.json`), 'utf8'),
    );
    const { width: W, height: H } = viewport;
    const BAND = 150;
    const R = 46;
    const PAD = 8;
    const shapes = [];
    const outline = ({ x, y, width, height }) => {
        const r = [x - PAD, y - PAD, width + 2 * PAD, height + 2 * PAD].map((n) => n.toFixed(1));
        const rect = `x="${r[0]}" y="${r[1]}" width="${r[2]}" height="${r[3]}" rx="6"`;
        shapes.push(`<rect ${rect} fill="none" stroke="#fff" stroke-width="14"/>`);
        shapes.push(`<rect ${rect} fill="none" stroke="#000" stroke-width="6"/>`);
    };
    const line = (x1, y1, x2, y2) => {
        const d = `x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}"`;
        shapes.push(`<line ${d} stroke="#000" stroke-width="6"/>`);
    };
    const label = (n, cx, cy, r = R) => {
        shapes.push(`<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${(r + 7).toFixed(1)}" fill="#fff"/>`);
        shapes.push(`<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${r.toFixed(1)}" fill="#000"/>`);
        shapes.push(
            `<text x="${cx.toFixed(1)}" y="${(cy + r * 0.36).toFixed(1)}" text-anchor="middle" font-family="IBM Plex Sans" font-weight="700" font-size="${(r * 1.3).toFixed(0)}" fill="#fff">${n}</text>`,
        );
    };
    const top = (b) => [b.x + b.width / 2, b.y - PAD];
    const bandY = -BAND / 2 - 6;

    // 1: the table's name and «Стіл вільний», one label above both.
    const one = marks['1'];
    one.forEach(outline);
    const oneX = (one[0].x + one.at(-1).x + one.at(-1).width) / 2;
    for (const b of one) line(oneX, bandY + R, ...top(b));
    label(1, oneX, bandY);
    // 2: the code, labelled on its centre.
    const [symbol] = marks['2'];
    outline(symbol);
    label(2, symbol.x + symbol.width / 2, symbol.y + symbol.height / 2, 72);
    // 3: «Принтер: …», labelled in the left band.
    const [strip] = marks['3'];
    outline(strip);
    const stripY = strip.y + strip.height / 2;
    line(-BAND / 2 + R, stripY, strip.x - PAD, stripY);
    label(3, -BAND / 2 - 6, stripY);
    // 4: the live dot, labelled above it.
    const [live] = marks['4'];
    outline(live);
    const liveX = live.x + live.width / 2;
    line(liveX, bandY + R, ...top(live));
    label(4, liveX, bandY);

    return [
        `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${-BAND} ${-BAND} ${W + BAND} ${H + BAND}" role="img" aria-label="Екран вільного стола">`,
        `<image href="data:image/png;base64,${png}" x="0" y="0" width="${W}" height="${H}" style="filter: grayscale(1)"/>`,
        `<rect x="0" y="0" width="${W}" height="${H}" fill="none" stroke="#000" stroke-width="3"/>`,
        ...shapes,
        '</svg>',
    ].join('\n');
}

function sheetFor({ code, table, pc, sticker }) {
    const source = readFileSync(path.join(HERE, 'sheet.html'), 'utf8');
    // The clause stands in the source so the check can see it; a box without
    // the sticker drops it.
    const withSticker = sticker ? source : source.replace(/<span class="sticker">.*?<\/span>/s, '');
    return withSticker
        .replaceAll('{{FONTS}}', fontFaces())
        .replaceAll('{{PICTURE}}', picture(code))
        .replaceAll('{{CHECK_QR}}', checkCode())
        .replaceAll('{{PC}}', escapeHtml(pc))
        .replaceAll('{{TABLE}}', escapeHtml(table))
        .replaceAll('{{DATE}}', DATE);
}

/** Which sides overflow their page, as laid out for print. */
const overflowing = (page) =>
    page.evaluate(() =>
        [...document.querySelectorAll('.page')]
            .map((side, index) => {
                const content = side.querySelector('.content');
                const over =
                    side.scrollHeight > side.clientHeight + 1 ||
                    content.scrollHeight > content.clientHeight + 1;
                // CSS px at 96 per inch: 25.4 / 96 mm each.
                const excess = Math.max(
                    side.scrollHeight - side.clientHeight,
                    content.scrollHeight - content.clientHeight,
                );
                return over ? { side: index + 1, mm: Math.round((excess * 25.4) / 96) } : null;
            })
            .filter((n) => n !== null),
    );

mkdirSync(OUT_DIR, { recursive: true });
const browser = await chromium.launch();
let failed = false;
try {
    for (const entry of TABLES) {
        const page = await browser.newPage();
        await page.emulateMedia({ media: 'print' });
        await page.setViewportSize({ width: 794, height: 1123 });
        const html = sheetFor(entry);
        if (htmlDir) writeFileSync(path.join(htmlDir, `pochatok-zminy-${entry.code}.html`), html);
        await page.setContent(html, { waitUntil: 'load' });
        await page.evaluate(() => document.fonts.ready);
        const folds = [];
        let over = await overflowing(page);
        if (over.some((o) => o.side === 2)) {
            await page.evaluate(() => document.body.classList.add('fold-print'));
            folds.push('side 2: the three printing rows folded into one');
        }
        if (over.some((o) => o.side === 1)) {
            await page.evaluate(() => document.body.classList.add('small-picture'));
            folds.push('side 1: the picture at 60 mm');
        }
        over = await overflowing(page);
        if (over.length > 0) {
            const sides = over.map((o) => `side ${o.side} by ${o.mm} mm`).join(' and ');
            console.error(`${entry.code}: ${sides} — does not fit A4 even after G8's folds`);
            failed = true;
            await page.close();
            continue;
        }
        const target = path.join(OUT_DIR, `pochatok-zminy-${entry.code}.pdf`);
        const pdf = await page.pdf({ path: target, preferCSSPageSize: true, printBackground: true });
        const pages = (pdf.toString('latin1').match(/\/Type\s*\/Page\b(?!s)/g) ?? []).length;
        if (pages !== 2) {
            console.error(`${entry.code}: the PDF has ${pages} pages, not 2`);
            failed = true;
        }
        console.log(
            `${path.relative(ROOT, target)}: ${pages} pages, ${DATE}${folds.length ? `; ${folds.join('; ')}` : ''}`,
        );
        await page.close();
    }
} finally {
    await browser.close();
}
process.exit(failed ? 1 : 0);
