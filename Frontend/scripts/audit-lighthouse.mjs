/**
 * Lighthouse across every route in App/App.tsx.
 *
 *   node scripts/audit-lighthouse.mjs [--cookie <jwt>]
 *
 * Expects a server already running on http://localhost:5173 (`npm run preview`).
 * Port 5173 is not arbitrary: it is in the backend's dev CORS_ORIGINS, so the
 * management screens can actually reach the API instead of failing preflight.
 *
 * IMPORTANT: build with VITE_API_BASE_URL pointing at a LOCAL backend. The
 * committed .env.production bakes in the factory server's address, and an audit
 * run must never send requests to the live plant. Put
 * `VITE_API_BASE_URL=http://localhost:8000` in .env.production.local (gitignored)
 * before `npm run build`.
 *
 * Without --cookie the management routes are measured as the login screen, which
 * says nothing about the screens people actually use. Mint a short-lived local
 * token with core.security.create_access_token against the dev database.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync, existsSync } from 'node:fs';
import { join } from 'node:path';

const ROUTES = [
    ['/', 'home-mobile'],
    ['/tablet', 'tablet-kiosk'],
    ['/foreman-confirm', 'foreman-confirm'],
    ['/read-only-shift/1', 'read-only-shift'],
    ['/foreman-dashboard', 'foreman-dashboard'],
    ['/director', 'director'],
    ['/warehouse', 'warehouse'],
    ['/tv', 'tv-dashboard'],
    ['/hr-dashboard', 'hr-dashboard'],
];

const LIGHTHOUSE_BIN = join(process.cwd(), 'node_modules', 'lighthouse', 'cli', 'index.js');
if (!existsSync(LIGHTHOUSE_BIN)) {
    console.error('lighthouse is not installed. Run: npm i -D lighthouse');
    process.exit(1);
}

const ORIGIN = process.env.AUDIT_ORIGIN || 'http://localhost:5173';
const OUT = join(process.cwd(), '.lighthouse');
mkdirSync(OUT, { recursive: true });

const cookieIdx = process.argv.indexOf('--cookie');
let headersPath = null;
if (cookieIdx !== -1 && process.argv[cookieIdx + 1]) {
    headersPath = join(OUT, 'headers.json');
    writeFileSync(
        headersPath,
        JSON.stringify({ Cookie: `worker_code=${process.argv[cookieIdx + 1]}` }),
    );
}

// Lighthouse drives any Chromium. Edge is what Windows machines actually have.
if (!process.env.CHROME_PATH) {
    for (const p of [
        'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
        'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
    ]) {
        if (existsSync(p)) {
            process.env.CHROME_PATH = p;
            break;
        }
    }
}

const rows = [];
for (const [route, slug] of ROUTES) {
    const json = join(OUT, `${slug}.json`);
    const args = [
        `${ORIGIN}${route}`,
        '--only-categories=performance,accessibility',
        '--output=json',
        `--output-path=${json}`,
        '--chrome-flags=--headless=new --no-sandbox --disable-gpu',
        '--quiet',
        '--no-enable-error-reporting',
    ];
    if (headersPath) args.push(`--extra-headers=${headersPath}`);

    try {
        // The lighthouse bin is resolved and run directly rather than through
        // `npx` with shell: true -- node warns about that (DEP0190) because the
        // arguments are concatenated into a shell string rather than escaped,
        // and one of ours is a URL.
        execFileSync(process.execPath, [LIGHTHOUSE_BIN, ...args], { stdio: 'ignore' });
    } catch {
        // Lighthouse still writes a report describing the failure.
    }

    const r = JSON.parse(readFileSync(json, 'utf-8'));
    const pct = (c) => (r.categories[c] ? Math.round(r.categories[c].score * 100) : null);
    const fails = r.categories.accessibility
        ? r.categories.accessibility.auditRefs
              .map((x) => r.audits[x.id])
              .filter((a) => a && a.score !== null && a.score < 1)
              .map((a) => a.id)
        : [];

    rows.push({
        route,
        perf: pct('performance'),
        a11y: pct('accessibility'),
        cls: r.audits['cumulative-layout-shift']?.displayValue ?? '-',
        lcp: r.audits['largest-contentful-paint']?.displayValue ?? '-',
        error: r.runtimeError ? r.runtimeError.code : null,
        fails,
    });
}

const pad = (s, n) => String(s).padEnd(n);
console.log(
    `${pad('ROUTE', 24)}${pad('PERF', 6)}${pad('A11Y', 6)}${pad('LCP', 9)}${pad('CLS', 7)}FAILURES`,
);
console.log('-'.repeat(88));
for (const r of rows) {
    console.log(
        pad(r.route, 24) +
            pad(r.error ?? r.perf, 6) +
            pad(r.error ?? r.a11y, 6) +
            pad(r.lcp, 9) +
            pad(r.cls, 7) +
            (r.fails.join(', ') || 'none'),
    );
}

writeFileSync(join(OUT, 'summary.json'), JSON.stringify(rows, null, 2));
console.log(`\nreports in ${OUT}`);
