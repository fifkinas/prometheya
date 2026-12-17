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
    // Since «Я-7»/«Я-19» the fill makes every table of the book a row, switched
    // off, and leaves no paper table: `canvas_service` answers `seeded` =
    // {created 100, linked 0, tables 100, planned 0} for the 140-item book, and
    // `schemeCodes.seededLine` says those numbers.
    await admin.getByRole('button', { name: 'Заповнити з книги залу' }).click();
    await admin.getByRole('dialog').getByRole('button', { name: 'Заповнити схему' }).click();
    await expect(admin.locator('[data-hall-item]')).toHaveCount(140);
    await expect(admin.getByTestId('seed-note')).toHaveText(
        'Схему заповнено: 100 столів - 100 у списку столів (створено вимкненими 100), 0 заготовок.',
    );
    await expect(admin.getByText(/версія 2/)).toBeVisible();
    await admin.screenshot({ path: 'e2e/.output/hall-plan-seeded.png' });

    // A packing table on the plan is already its row: the table's own card
    // («Я-20» D3) opens beside the plan, off, its code still editable because
    // it has never worked. Switching it on is the table's own write, with no
    // save of the drawing behind it.
    await admin.locator('[data-hall-item="wp-p1_1"]').click();
    const panel = admin.locator('aside');
    await expect(panel.getByLabel('Код столу')).toHaveValue('p1_1');
    await expect(panel.getByText('Вимкнений', { exact: true })).toBeVisible();
    await panel.getByRole('button', { name: 'Увімкнути стіл', exact: true }).click();
    await expect(panel.getByRole('button', { name: 'Вимкнути стіл', exact: true })).toBeVisible();
    await expect(panel.getByText('Увімкнений', { exact: true })).toBeVisible();

    // The same row in «Столи», the tables' own list.
    await admin.goto('/panel/production/tables');
    const row = admin.getByRole('row').filter({
        has: admin.getByRole('button', { name: 'Відкрити стіл p1_1', exact: true }),
    });
    await expect(row).toContainText('Упаковка 1_1');
    await expect(row).toContainText('Увімкнений');

    // After a reload the plan points at the row: it is a table like any other.
    await admin.goto('/panel/production');
    await admin.getByRole('link', { name: 'Схема залу' }).click();
    await admin.locator('[data-hall-item="wp-p1_1"]').click();
    await expect(panel.getByLabel('Назва')).toHaveValue('Упаковка 1_1');
    await expect(panel.getByText('Увімкнений', { exact: true })).toBeVisible();
    await admin.screenshot({ path: 'e2e/.output/hall-plan-table.png' });

    await admin.context().close();
});
