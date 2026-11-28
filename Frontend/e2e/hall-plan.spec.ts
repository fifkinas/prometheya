import { expect, test } from '@playwright/test';

import { desk, readSeed } from './fixtures.ts';

test('the hall plan fills from the workbook, and a table made on it becomes a row the plan points at', async ({
    browser,
}) => {
    const seed = readSeed();
    const admin = await desk(browser, seed.people.admin.cookie);

    // The way in is a production tab of the one panel: «Схема залу» in the
    // header of «Виробництво» opens «Розподіл» in its «Схема» mode in place
    // («Я-2»; P-159 amendment 2, E9 — the link never left, the old way in did).
    await admin.goto('/panel/production');
    await admin.getByRole('link', { name: 'Схема залу' }).click();
    await expect(admin.getByRole('button', { name: 'Схема', exact: true })).toHaveAttribute(
        'aria-pressed',
        'true',
    );
    await expect(admin.getByText(/Схема залу ще порожня/)).toBeVisible();

    // The first drawing: asked first, because it creates rows nobody can delete.
    // The counts are the server's, said after the fill (the 140-item seed:
    // 100 tables, 56 of them in the list, 44 on paper).
    await admin.getByRole('button', { name: 'Заповнити з книги залу' }).click();
    await admin.getByRole('dialog').getByRole('button', { name: 'Заповнити схему' }).click();
    await expect(admin.locator('[data-hall-item]')).toHaveCount(140);
    await expect(admin.getByTestId('seed-note')).toContainText('100 столів — 56 у списку столів');
    await expect(admin.getByTestId('seed-note')).toContainText('44 заготовки');
    await expect(admin.getByText(/версія 2/)).toBeVisible();
    await admin.screenshot({ path: 'e2e/.output/hall-plan-seeded.png' });

    // A packing table is on paper until somebody creates it.
    await admin.locator('[data-hall-item="wp-p1_1"]').click();
    const panel = admin.locator('aside');
    await expect(panel.getByLabel('Код стола')).toHaveValue('p1_1');
    await panel.getByRole('button', { name: 'Створити стіл' }).click();
    await expect(panel.getByRole('button', { name: 'Вимкнути стіл' })).toBeVisible();
    await admin.getByRole('button', { name: 'Зберегти схему' }).click();
    await expect(admin.getByText(/версія 3/)).toBeVisible();

    // After a reload the plan points at the row: it is a table like any other.
    await admin.goto('/personnel?mode=scheme');
    await admin.locator('[data-hall-item="wp-p1_1"]').click();
    await expect(panel.getByText('Упаковка 1_1', { exact: true })).toBeVisible();
    await expect(panel.getByText('Вільний', { exact: true })).toBeVisible();
    await admin.screenshot({ path: 'e2e/.output/hall-plan-table.png' });

    await admin.context().close();
});
