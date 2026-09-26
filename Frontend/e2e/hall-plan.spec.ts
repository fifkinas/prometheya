import { expect, test } from '@playwright/test';

import { desk, readSeed } from './fixtures.ts';

test('the hall plan fills from the workbook, and a table made on it becomes a row the plan points at', async ({
    browser,
}) => {
    const seed = readSeed();
    const admin = await desk(browser, seed.people.admin.cookie);

    // The way in is the production panel: «Огляд» → «Виробництво».
    await admin.goto('/control-panel');
    await admin.getByRole('tab', { name: 'Виробництво' }).click();
    await admin.getByRole('link', { name: 'Схема залу' }).click();
    await expect(admin.getByRole('heading', { name: 'Схема залу' })).toBeVisible();
    await expect(admin.getByText('Схема залу ще порожня')).toBeVisible();

    // The first drawing: asked first, because it creates rows nobody can delete.
    await admin.getByRole('button', { name: 'Заповнити з книги залу' }).click();
    await expect(admin.getByText(/56 столів пайки й зварки/)).toBeVisible();
    await admin.getByRole('button', { name: 'Заповнити схему' }).click();
    await expect(admin.locator('[data-hall-item]')).toHaveCount(123);
    await expect(admin.getByText(/версія 2/)).toBeVisible();
    await admin.screenshot({ path: 'e2e/.output/hall-plan-seeded.png' });

    // A packing table is on paper until somebody creates it.
    await admin.getByRole('button', { name: 'Редагувати схему' }).click();
    await admin.locator('[data-hall-item="wp-p1_1"]').click();
    const panel = admin.locator('aside');
    await expect(panel.getByLabel('Код стола')).toHaveValue('p1_1');
    await panel.getByRole('button', { name: 'Створити стіл' }).click();
    await expect(panel.getByRole('button', { name: 'Вимкнути стіл' })).toBeVisible();
    await admin.getByRole('button', { name: 'Зберегти схему' }).click();
    await expect(admin.getByText(/версія 3/)).toBeVisible();

    // After a reload the plan points at the row: it is a table like any other.
    await admin.reload();
    await admin.locator('[data-hall-item="wp-p1_1"]').click();
    await expect(panel.getByText('Упаковка 1_1', { exact: true })).toBeVisible();
    await expect(panel.getByText('Вільний', { exact: true })).toBeVisible();
    await admin.screenshot({ path: 'e2e/.output/hall-plan-table.png' });

    await admin.context().close();
});
