import { expect, test, type Page } from '@playwright/test';

import { serialForPeople } from '../src/lib/serial.ts';
import { assembleUnits, mintUnits, readSeed, unlockStation, wedgeScan } from './fixtures.ts';
import type { SeedState } from './stack.ts';

/**
 * The scanner's own word on two benches no other flow covers («СК-6»): a
 * badge seats a person on a soldering table and opens their cabinet, a short
 * burst and a slow one are named for what they are, and the «ВТК» bench takes
 * «Готово» by the scan alone («СК-15»).
 */

const FREE_TABLE = 'Стіл вільний';
const BADGE_REFUSED = 'Бейдж не діє. Новий видає бригадир або відділ кадрів.';
const UNATTRIBUTED =
    'Стіл не закріплений — виробіток нікому не зараховано. Відскануйте QR зі столу своїм телефоном.';
const SHORT = 'Код закороткий: 4 символи, не 10 — відскануйте етикетку ще раз';
const SLOW = 'Сканер повільний — перевірте кабель або USB-хаб';

function lastScan(page: Page) {
    return page.getByRole('status').filter({ hasText: 'Останнє сканування' });
}

/** A unit through assembly, welding and soldering, ready for the «ВТК» bench. */
async function solderedUnit(page: Page, seed: SeedState): Promise<string> {
    const [serial] = await mintUnits(page, seed, 1);
    if (!serial) throw new Error('the assembly route minted no unit');
    await assembleUnits(page, seed, [serial]);
    for (const place of [seed.workplaces.vtk_weld, seed.workplaces.vtk_solder]) {
        const response = await page.request.post('/api/v1/production/scan', {
            data: { serial, workplace_code: place.code },
        });
        expect(response.status(), await response.text()).toBe(200);
    }
    return serial;
}

test('a badge seats the solderer and opens the cabinet; a short burst and a dead badge are named', async ({
    page,
}) => {
    const seed = readSeed();
    const table = seed.workplaces.badge;
    const person = seed.people.badged;

    await unlockStation(page, table.code, seed.kiosk_password);
    const header = page.locator('header');
    await expect(header).toContainText(table.label);
    await expect(header).toContainText(FREE_TABLE);

    // The badge on the table's own scanner: no phone, no keyboard.
    // The cabinet sits inside the header and names the person too, so the
    // header's own line is the first of the two.
    await wedgeScan(page, seed.badges.badged);
    const seated = header.getByText(person.full_name, { exact: true }).first();
    await expect(seated).toBeVisible();
    await expect(page.getByRole('complementary', { name: 'Мій кабінет' })).toBeVisible();

    // Four characters is a scanner that lost most of a label — said, not dropped.
    await wedgeScan(page, '0017');
    await expect(lastScan(page)).toContainText(SHORT);

    // A badge nobody issued is refused in the header, and the seat stays.
    await wedgeScan(page, '1234567890123456789012345');
    await expect(header.getByRole('alert')).toHaveText(BADGE_REFUSED);
    await expect(seated).toBeVisible();
});

test('the «ВТК» bench takes a slow scan with a warning and records «Готово» by the scan', async ({
    page,
}) => {
    const seed = readSeed();
    const table = seed.workplaces.testing;

    await unlockStation(page, table.code, seed.kiosk_password);
    await expect(page.locator('header')).toContainText(table.label);
    // «Р-27n» (P-165 D6, docs/stations.md «The free screen»): with nobody at
    // the bench the work area is its login code, and «Брак» with the line
    // «Скан записує «Готово». …» stands only while somebody is seated. The
    // scan below still records «Готово» on a free bench, unattributed.
    await expect(page.getByText(`Стіл «${table.label}» вільний`)).toBeVisible();
    await expect(page.getByText('Скан записує «Готово».', { exact: false })).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Брак', exact: true })).toHaveCount(0);

    const serial = await solderedUnit(page, seed);

    // 150 ms between keys: past the 120 ms a healthy wedge keeps, inside the
    // 400 ms a tired cable still makes. Taken, and named slow.
    await page.keyboard.type(serial, { delay: 150 });
    await page.keyboard.press('Enter');

    // «СК-15»: the scan is the verdict — no tap after it.
    const feedback = lastScan(page);
    // The tile names the pack by its label number, «№ 17» («З-12»).
    await expect(feedback).toContainText(serialForPeople(serial));
    await expect(feedback).toContainText(UNATTRIBUTED);
    await expect(feedback).toContainText(SLOW);

    const done = page
        .getByText('Готово на цьому столі сьогодні', { exact: true })
        .locator('xpath=..');
    await expect(done).toHaveText(/сьогодні\s*1$/);
});
