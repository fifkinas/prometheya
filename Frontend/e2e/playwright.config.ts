import { defineConfig, devices } from '@playwright/test';

import { BASE_URL } from './stack.ts';

/**
 * The browser flows of batch «З», against docker-compose.e2e.yml only.
 *
 *     npm run e2e        (from Frontend/; Docker running; once: npx playwright install chromium)
 *
 * global-setup builds and seeds the stack, global-teardown takes it down with
 * `down -v`. One worker, in file order: the flows share one database and one
 * client address, and the kiosk unlock is rate-limited per address.
 */
export default defineConfig({
    testDir: '.',
    testMatch: '*.spec.ts',
    // The one-screen check answers its own requests and runs without this
    // stack: `npm run e2e:fit`, e2e/fit.config.ts.
    testIgnore: 'station-fit.spec.ts',
    outputDir: '.output/results',
    globalSetup: './global-setup.ts',
    globalTeardown: './global-teardown.ts',
    workers: 1,
    fullyParallel: false,
    retries: 0,
    forbidOnly: true,
    // The displacement flow waits out a phone's 30-second poll.
    timeout: 120_000,
    expect: { timeout: 15_000 },
    reporter: [['list']],
    use: {
        baseURL: BASE_URL,
        locale: 'uk-UA',
        timezoneId: 'Europe/Kyiv',
        trace: 'retain-on-failure',
        screenshot: 'only-on-failure',
        // The precache is not under test, and a worker left over from an
        // earlier page would answer from a cache instead of this stack.
        serviceWorkers: 'block',
    },
    projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});
