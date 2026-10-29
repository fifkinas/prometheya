import { chromium, type FullConfig } from '@playwright/test';

/**
 * Open the two kiosk pages once before the cases start, so the dev server has
 * compiled them and pre-bundled every dependency they import. Without it the
 * first cases wait on a cold compile, and a dependency found mid-run makes
 * Vite reload the page under a case that is measuring it.
 *
 * Nothing leaves the browser: every `/api/` request is refused here and the
 * socket is played with no answers, so the pages stop at whatever screen
 * they reach.
 */
export default async function warmUp(config: FullConfig): Promise<void> {
    const baseURL = config.projects[0]?.use.baseURL;
    if (!baseURL) throw new Error('fit.config.ts names no baseURL');
    const browser = await chromium.launch();
    try {
        const page = await browser.newPage({ baseURL, serviceWorkers: 'block' });
        await page.route(
            (url) => url.pathname.startsWith('/api/'),
            (route) => route.fulfill({ status: 404, json: { detail: 'warm-up' } }),
        );
        await page.routeWebSocket(
            (url) => url.pathname === '/ws',
            () => undefined,
        );
        for (const target of ['/station/weld_1', '/station/asm_1', '/tablet']) {
            await page.goto(target, { waitUntil: 'networkidle', timeout: 170_000 });
        }
    } finally {
        await browser.close();
    }
}
