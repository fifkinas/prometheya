import { expect, test } from '@playwright/test';

import { WEDGE_REPEAT_MS } from '../src/features/stations/useWedgeScanner.ts';
import { mintUnits, readSeed, unlockStation, wedgeScan } from './fixtures.ts';

const NO_SCAN_YET = "Відскануйте етикетку виробу. Номер з'явиться тут.";
const UNATTRIBUTED =
    'Стіл не закріплений — виробіток нікому не зараховано. Відскануйте QR зі столу своїм телефоном.';
const ASSEMBLED_AGAIN = new RegExp(
    'Цей пакет зібрали \\d{2}\\.\\d{2} о \\d{2}:\\d{2}, стіл не був закріплений\\. ' +
        'Якщо це інший акумулятор — скануйте його власну етикетку\\.',
);

test('the assembly table turns a printed blank into a pack, and refuses the same label twice', async ({
    page,
}) => {
    const seed = readSeed();
    const assembly = seed.workplaces.assembly;

    await unlockStation(page, assembly.code, seed.kiosk_password);
    await expect(page.locator('header')).toContainText(assembly.label);

    const [packed, second] = await mintUnits(page, seed, 2);
    if (!packed || !second) {
        throw new Error('the assembly route minted fewer than two units');
    }

    const feedback = page.getByRole('status').filter({ hasText: 'Останнє сканування' });
    await expect(feedback).toContainText(NO_SCAN_YET);

    // The day's figure is read through its caption, and relative to what it
    // already holds: every spec of the run shares this stack, so the only
    // honest assertion is that a scan moved the figure by one.
    const assembledToday = page.getByText('Зібрано на цьому столі сьогодні').locator('xpath=../..');
    const digitsOf = async () => Number((await assembledToday.innerText()).replace(/\D+/g, ''));
    const before = await digitsOf();

    // The holder is filled and the label is on it — this scan is what makes
    // the number a pack. Nobody is bound to this table, so the event is
    // written all the same and the station says whose output it is not.
    await wedgeScan(page, packed);
    await expect(feedback).toContainText(packed);
    await expect(feedback).toContainText('Зібрано');
    await expect(feedback).toContainText(UNATTRIBUTED);
    await expect(assembledToday).toContainText(String(before + 1));

    // The same label again, after the hook's own repeat window. The refusal
    // names when the pack was assembled and by whom — and where a name would
    // stand it says that nobody held the table.
    await page.waitForTimeout(WEDGE_REPEAT_MS + 100);
    await wedgeScan(page, packed);
    await expect(feedback).toContainText(ASSEMBLED_AGAIN);

    // A refused scan writes nothing: the table's day still holds the one pack.
    await expect(assembledToday).toContainText(String(before + 1));

    await wedgeScan(page, second);
    await expect(feedback).toContainText(second);
    await expect(assembledToday).toContainText(String(before + 2));
});
