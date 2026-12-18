import { expect, test } from '@playwright/test';

import { WEDGE_REPEAT_MS } from '../src/features/stations/useWedgeScanner.ts';
import { serialForPeople } from '../src/lib/serial.ts';
import { mintUnits, readSeed, unlockStation, wedgeScan } from './fixtures.ts';

// The free table's work area: the table's one code («СК-23», `LoginQrTile`).
const LOGIN_TILE = { name: 'Код столу' } as const;
// The station's own line for a scan nobody is credited with («КЯ-13»,
// `LastScanFeedback.UNATTRIBUTED_LINE`), retyped: importing it would load the
// station's modules into Node.
const UNATTRIBUTED =
    'Записано, але нікому не зараховано - за столом нікого. Увійдіть бейджем або QR';
const ASSEMBLED_AGAIN = new RegExp(
    'Цей пакет зібрали \\d{2}\\.\\d{2} о \\d{2}:\\d{2}, стіл не був закріплений\\. ' +
        'Якщо це інший акумулятор - скануйте його власну етикетку\\.',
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

    // Nobody holds the table, so its work area is the login code until the
    // first scan («СК-17»).
    const feedback = page.getByRole('status').filter({ hasText: 'Останнє сканування' });
    await expect(page.getByRole('region', LOGIN_TILE)).toBeVisible();

    // The day's figure is relative to what it already holds: every spec of
    // the run shares this stack, so the only honest assertion is that a scan
    // moved the figure by one. Before the first scan the figure is not on the
    // screen (the login code is), so it is read from the station's own route.
    const viewed = await page.request.get(`/api/v1/production/station/${assembly.code}`);
    expect(viewed.status(), await viewed.text()).toBe(200);
    const before = ((await viewed.json()) as { data: { today: { assembled: number } } }).data.today
        .assembled;
    const assembledToday = page.getByText('Зібрано на цьому столі сьогодні').locator('xpath=..');
    const showsAssembled = (count: number) => new RegExp(`сьогодні\\s*${String(count)}$`);

    // The holder is filled and the label is on it — this scan is what makes
    // the number a pack. Nobody is bound to this table, so the event is
    // written all the same and the station says whose output it is not.
    await wedgeScan(page, packed);
    // The station names a pack by its label number, «№ 17» («З-12»).
    await expect(feedback).toContainText(serialForPeople(packed));
    await expect(feedback).toContainText('Зібрано');
    await expect(feedback).toContainText(UNATTRIBUTED);
    await expect(page.getByRole('region', LOGIN_TILE)).toBeHidden();
    await expect(assembledToday).toHaveText(showsAssembled(before + 1));

    // The same label again, after the hook's own repeat window. The refusal
    // names when the pack was assembled and by whom — and where a name would
    // stand it says that nobody held the table.
    await page.waitForTimeout(WEDGE_REPEAT_MS + 100);
    await wedgeScan(page, packed);
    await expect(feedback).toContainText(ASSEMBLED_AGAIN);

    // A refused scan writes nothing: the table's day still holds the one pack.
    await expect(assembledToday).toHaveText(showsAssembled(before + 1));

    await wedgeScan(page, second);
    await expect(feedback).toContainText(serialForPeople(second));
    await expect(assembledToday).toHaveText(showsAssembled(before + 2));
});
