import { expect, test } from '@playwright/test';

/**
 * The retired screens through the real nginx («СК-9b», 11.11.2026): the wall
 * kiosk `/tablet` and the shop-floor display `/tv` («Р-27b») each end on the
 * login page. A bookmark on an old device asks nginx for the path first, so
 * this proves the SPA fallback (`try_files … /index.html`) as well as the two
 * redirects in App.tsx — a vitest render sees only the second.
 */
for (const retired of ['/tablet', '/tv']) {
    test(`${retired} ends on the login page`, async ({ browser }) => {
        // A fresh context: no cookie, as on a device nobody has signed in on.
        const context = await browser.newContext();
        const page = await context.newPage();

        const answer = await page.goto(retired);
        expect(answer?.status()).toBe(200);

        await expect(page).toHaveURL(/\/$/);
        await expect(page.getByRole('heading', { name: 'Вхід у систему' })).toBeVisible();

        await context.close();
    });
}
