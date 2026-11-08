import { expect, test } from '@playwright/test';

import { desk, phone, readSeed } from './fixtures.ts';

/**
 * «П-10»: a table taken from the cabinet, with no sticker scanned.
 *
 * The camera door is a unit test (`QrScanner.test.tsx`): a browser test would
 * need Chromium's fake camera fed a video of the sticker. The code door and
 * the hall plan are here, on the phone's own viewport.
 *
 * Runs after `hall-plan.spec.ts` (files run in name order, one worker), whose
 * first step needs an empty hall; this spec replaces the drawing with a small
 * one of its own.
 */
test('a table is taken from the cabinet by its code, and again on the hall plan', async ({
    browser,
}) => {
    const seed = readSeed();
    const table = seed.workplaces.take;
    const seeker = await phone(browser, seed.people.seeker.cookie);

    // At no table: the «Стіл» card on «Сьогодні» says so and offers the doors
    // («Р-27» pass 2).
    await seeker.goto('/cabinet');
    const card = seeker.getByRole('region', { name: 'Стіл' });
    await expect(card.getByRole('heading', { name: 'Ви зараз не за столом' })).toBeVisible();
    await card.getByRole('button', { name: 'Взяти стіл' }).click();
    const doors = seeker.getByRole('dialog', { name: 'Взяти стіл' });

    // The code door.
    await doors.getByLabel('Код стола').fill(table.code.toUpperCase());
    await doors.getByRole('button', { name: 'Зайняти стіл' }).click();
    const release = doors.getByRole('button', { name: 'Звільнити стіл' });
    await expect(release).toBeVisible();
    await expect(doors.getByRole('heading', { name: table.label })).toBeVisible();

    // Let go: back on «Сьогодні», the card offering a table again.
    await release.click();
    await expect(seeker.getByRole('tab', { name: 'Сьогодні' })).toHaveAttribute(
        'aria-selected',
        'true',
    );
    await expect(card.getByRole('heading', { name: 'Ви зараз не за столом' })).toBeVisible();

    // The plan door: the director draws the table into the welding zone.
    const admin = await desk(browser, seed.people.admin.cookie);
    const hall = await admin.request.get('/api/v1/production/hall');
    expect(hall.ok()).toBe(true);
    const { data } = (await hall.json()) as { data: { version: number } };
    const saved = await admin.request.put('/api/v1/production/hall', {
        data: {
            version: data.version,
            items: [
                {
                    id: 'zone-w',
                    kind: 'zone',
                    x: 0,
                    y: 0,
                    w: 400,
                    h: 240,
                    z: 0,
                    payload: { label: 'Зварка', letter: 'w' },
                },
                {
                    id: `wp-${table.code}`,
                    kind: 'workplace',
                    x: 160,
                    y: 80,
                    w: 80,
                    h: 80,
                    z: 2,
                    payload: { workplace_id: table.id },
                },
            ],
        },
    });
    expect(saved.ok()).toBe(true);
    await admin.context().close();

    await seeker.reload();
    await seeker
        .getByRole('region', { name: 'Стіл' })
        .getByRole('button', { name: 'Взяти стіл' })
        .click();
    await expect(seeker.getByRole('heading', { name: 'Схема залу' })).toBeVisible();
    await seeker.locator(`[data-hall-item="wp-${table.code}"]`).click();
    const sheet = seeker.getByRole('dialog', { name: table.label });
    await expect(sheet.getByText('Вільний', { exact: true })).toBeVisible();
    await seeker.screenshot({ path: 'e2e/.output/take-table-plan.png' });
    await sheet.getByRole('button', { name: 'Зайняти стіл' }).click();
    // The doors' page turns into the table's; the «Стіл» card under it says
    // the same since «Р-27» pass 2, so the button is looked for on the page.
    await expect(doors.getByRole('button', { name: 'Звільнити стіл' })).toBeVisible();
    await expect(doors.getByRole('heading', { name: table.label })).toBeVisible();

    await seeker.context().close();
});
