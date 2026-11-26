import { expect, test } from '@playwright/test';

import { desk, loginAsDirector, readSeed } from './fixtures.ts';

/**
 * «CI-2»: the director signs in with a password and the Telegram step, and the
 * control panel opens. Until this spec nothing in CI logged in as management at
 * all — the flows used the kiosk password and the workers' QR — and the seeded
 * director had no password, so every reviewer who opened the panel on this
 * stack met the promotion screen («Х-4») and wrote a hash into the database by
 * hand.
 */
test('the director signs in with the password and the Telegram step, and the panel opens «Пристрої» and «Система»', async ({
    browser,
}) => {
    const seed = readSeed();
    const page = await desk(browser);

    await loginAsDirector(page, seed);

    // The old address still answers: it lands on «Огляд» of the one panel.
    await page.goto('/control-panel');
    // The panel's first section, not the promotion screen: the seed left
    // nothing pending.
    await expect(page.getByRole('heading', { level: 1, name: 'Огляд' })).toBeVisible();
    await expect(page.getByText(/Вас підвищено/)).toBeHidden();

    // «Р-27» pass 3a: the sidebar lists the eight sections of «Панель» as
    // links, and «Пристрої» is a tab inside «Система». A section or a tab with
    // something unread carries «нове» in its name, so the names are matched
    // from the start.
    const sections = page.getByRole('navigation', { name: 'Розділи панелі' });
    await sections.getByRole('link', { name: /^Система/ }).click();
    await expect(page.getByRole('heading', { level: 1, name: 'Система' })).toBeVisible();
    const tabs = page.getByRole('tablist', { name: 'Розділ «Система»' });
    await tabs.getByRole('tab', { name: /^Пристрої/ }).click();
    await expect(tabs.getByRole('tab', { name: /^Пристрої/, selected: true })).toBeVisible();
    // The server's card is drawn from the devices answer, so it proves the
    // route let the director through, not only that the tab was clicked.
    await expect(page.getByRole('heading', { name: 'Сервер', exact: true })).toBeVisible();

    // Since «Р-27d» (f5f59425) the server's load lives on the «Стан» tab of
    // «Система»; the section no longer has a tab named after itself.
    await tabs.getByRole('tab', { name: /^Стан/ }).click();
    await expect(tabs.getByRole('tab', { name: /^Стан/, selected: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Навантаження сервера' })).toBeVisible();
});
