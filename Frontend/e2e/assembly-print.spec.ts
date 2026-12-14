import { expect, test } from '@playwright/test';

import { serialForPeople } from '../src/lib/serial.ts';
import { readSeed, unlockStation } from './fixtures.ts';

const QUANTITY = 3;

test('assembly prints one label per unit on the MOCK printer, and a reprint keeps the serial', async ({
    page,
}) => {
    const seed = readSeed();
    const assembly = seed.workplaces.assembly;

    await unlockStation(page, assembly.code, seed.kiosk_password);
    await expect(page.locator('header')).toContainText(assembly.label);
    // A free table's work area is its login code («СК-17»); the pick list
    // is behind «Замовлення». The seed made its battery the current article, and
    // since «СК-19» that is an offer, not the pick: the print stays disabled,
    // saying why, until the offer is tapped.
    await page.getByRole('button', { name: 'Замовлення', exact: true }).click();
    await page.getByRole('button', { name: 'Друк без замовлення' }).click();
    const nothingPicked = page.getByRole('button', { name: 'Друкувати етикетки' });
    await expect(nothingPicked).toBeDisabled();
    await expect(page.getByText('Оберіть виріб — нічого не вибрано')).toBeVisible();
    await page.reload();
    await page.getByRole('button', { name: 'Замовлення', exact: true }).click();
    await page.getByRole('button', { name: 'Друк без замовлення' }).click();
    await expect(nothingPicked).toBeDisabled();
    await page.getByRole('button', { name: `Поточний на заводі: ${seed.battery.name}` }).click();
    await expect(page.getByText('Оберіть виріб — нічого не вибрано')).toBeHidden();

    await page.getByLabel('Кількість етикеток').fill(String(QUANTITY));
    // Since «У-4a» the run prints only after every fact on the card is ticked.
    const checks = page.getByRole('group', { name: 'Звірте з тим, що на столі' });
    for (const box of await checks.getByRole('checkbox').all()) await box.check();
    const created = page.waitForResponse(
        (r) => r.request().method() === 'POST' && r.url().endsWith('/api/v1/production/units'),
    );
    // Three takes «етикетки», not «етикеток».
    await page.getByRole('button', { name: `Друкувати ${String(QUANTITY)} етикетки` }).click();
    const createdResponse = await created;
    expect(createdResponse.status()).toBe(200);
    const batch = (
        (await createdResponse.json()) as {
            data: { units: { serial: string }[]; printer_label: string };
        }
    ).data;
    const serials = batch.units.map((unit) => unit.serial);
    expect(serials).toHaveLength(QUANTITY);
    expect(new Set(serials).size).toBe(QUANTITY);
    for (const serial of serials) expect(serial).toMatch(/^\d{10}$/);

    // «ДР-2»: the run card follows the run on its printer. MOCK is one of the
    // server's own printers, which never say what came out (`confirm_mode`
    // NULL), so card C reads «Надіслано на принтер k із n», not
    // «Надруковано» (docs/printing.md «The run card»).
    const card = page.getByRole('region', { name: 'Друк наклейок' });
    await expect(
        card.getByRole('heading', { name: `Надіслано на принтер ${QUANTITY} із ${QUANTITY}` }),
    ).toBeVisible({ timeout: 30_000 });
    await expect(card).toContainText(batch.printer_label);

    // Every serial minted is listed by its label number, «№ 17» («З-12»),
    // each with its own reprint, behind «Передрукувати» — since «ДР-6» the
    // table's labels as the server keeps them.
    await page.getByRole('button', { name: 'Передрукувати', exact: true }).click();
    const reprintButtons = page.getByRole('button', { name: /^Передрукувати №\s\d+$/ });
    await expect(reprintButtons).toHaveCount(QUANTITY);
    for (const serial of serials) {
        await expect(page.getByText(serialForPeople(serial), { exact: true })).toBeVisible();
    }

    // A creased label: the reprint repeats the serial and mints nothing.
    const first = serials[0] ?? '';
    const reprinted = page.waitForResponse((r) =>
        r.url().endsWith(`/api/v1/production/units/${first}/reprint`),
    );
    await page.getByRole('button', { name: `Передрукувати ${serialForPeople(first)}` }).click();
    const reprintResponse = await reprinted;
    expect(reprintResponse.status()).toBe(200);
    const again = ((await reprintResponse.json()) as { data: { serial: string } }).data;
    expect(again.serial).toBe(first);
    await expect(page.getByText(`Надіслано ще раз: ${batch.printer_label}`)).toBeVisible();

    await expect(reprintButtons).toHaveCount(QUANTITY);
    const listed = await reprintButtons.evaluateAll((buttons) =>
        buttons.map((b) => (b.getAttribute('aria-label') ?? '').replace('Передрукувати ', '')),
    );
    expect(listed.sort()).toEqual(serials.map(serialForPeople).sort());
});
