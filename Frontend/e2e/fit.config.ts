import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { defineConfig, devices } from '@playwright/test';

/**
 * The one-screen check of the station («СК-17»):
 *
 *     npm run e2e:fit    (from Frontend/; once: npx playwright install chromium)
 *
 * Unlike `npm run e2e` it needs no Docker, no backend and no database: the
 * pages are served by the Vite dev server this config starts on its own port,
 * and the spec answers every `/api/` request and the `/ws` socket itself
 * from the station test fixtures. It never reaches the e2e compose stack, so
 * it writes no shift and cannot pollute anything. A host check, not a CI gate:
 * the screenshots are for a person to look at.
 *
 * `STATION_FIT_DIR` says where the screenshots and the per-case numbers go;
 * without it they land in e2e/.output/station-fit (git-ignored).
 */
const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND = path.resolve(HERE, '..');
const PORT = Number(process.env.FIT_PORT ?? 5399);
const ORIGIN = `http://127.0.0.1:${String(PORT)}`;

export default defineConfig({
    testDir: '.',
    testMatch: [
        'station-fit.spec.ts',
        'p27-panel.spec.ts',
        'p27-overview.spec.ts',
        'p27-profile.spec.ts',
        'order-form-fit.spec.ts',
        'orders-look.spec.ts',
        'dialog-lock.spec.ts',
    ],
    outputDir: '.output/fit-results',
    globalSetup: './fit-warmup.ts',
    // Everything is answered in the browser, so the cases share nothing and
    // may run side by side.
    fullyParallel: true,
    workers: 4,
    retries: 0,
    forbidOnly: true,
    // The warm-up (fit-warmup.ts) has the dev server compile the pages first.
    timeout: 90_000,
    expect: { timeout: 15_000 },
    reporter: [['list']],
    use: {
        baseURL: ORIGIN,
        locale: 'uk-UA',
        timezoneId: 'Europe/Kyiv',
        trace: 'retain-on-failure',
        // A worker would answer from its precache instead of the dev server.
        serviceWorkers: 'block',
    },
    webServer: {
        command: `npx vite --host 127.0.0.1 --port ${String(PORT)} --strictPort`,
        cwd: FRONTEND,
        url: ORIGIN,
        reuseExistingServer: false,
        timeout: 180_000,
        stdout: 'ignore',
        stderr: 'pipe',
    },
    projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});
