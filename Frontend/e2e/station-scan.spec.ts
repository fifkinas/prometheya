import { expect, test } from '@playwright/test';

import { WEDGE_REPEAT_MS } from '../src/features/stations/useWedgeScanner.ts';
import { serialForPeople } from '../src/lib/serial.ts';
import {
    assembleUnits,
    literal,
    mintUnits,
    phone,
    readSeed,
    unlockStation,
    wedgeScan,
} from './fixtures.ts';

test('a wedge scan at welding is credited to the bound worker, a repeat is refused, soldering refuses an unwelded unit', async ({
    page,
    browser,
}) => {
    const seed = readSeed();
    const welder = seed.people.welder;
    const weld = seed.workplaces.weld;
    const solder = seed.workplaces.solder;

    // The wall PC: locked until the kiosk password goes in.
    await unlockStation(page, weld.code, seed.kiosk_password);
    const header = page.locator('header');
    await expect(header).toContainText(weld.label);
    await expect(header).toContainText('Стіл вільний');

    // The welder takes the table from his own phone, at the table's QR.
    const welderPhone = await phone(browser, welder.cookie);
    await welderPhone.goto(`/w/${weld.code}`);
    await expect(welderPhone.getByText('Стіл вільний.', { exact: true })).toBeVisible();
    await welderPhone.getByRole('button', { name: 'Зайняти стіл' }).click();
    await expect(welderPhone.getByText('Ви за столом', { exact: true })).toBeVisible();
    await expect(
        welderPhone.getByText('Сканування на цьому столі зараховуються вам.'),
    ).toBeVisible();

    // The station hears the binding on its socket (or its 30 s poll) and names
    // him in the person column («Р-27» pass 1; the header names the table).
    await expect(
        page.getByRole('region', { name: 'Людина за столом' }).getByText(welder.full_name, {
            exact: true,
        }),
    ).toBeVisible({ timeout: 40_000 });

    const [credited, unwelded, blank] = await mintUnits(page, seed, 3);
    if (!credited || !unwelded || !blank) {
        throw new Error('the assembly route minted fewer than three units');
    }

    // No «nothing scanned yet» check here: the tile opens on the table's own
    // last scan, and `station-outage.spec.ts` scanned on this table just
    // before. Every assertion below names the serial it scanned.
    const feedback = page.getByRole('status').filter({ hasText: 'Останнє сканування' });

    // Since «П-1» a printed label is a blank. The welding bench refuses it and
    // names the bench that turns it into a pack, so nothing is ever welded
    // onto a number nobody scanned onto a filled holder.
    await wedgeScan(page, blank);
    // The station names a pack by its label number, «№ 17» («З-12»).
    await expect(feedback).toContainText(serialForPeople(blank));
    await expect(feedback).toContainText(
        'Цей номер ще не зібрано: етикетку надруковано, але на столі збирання її не сканували. ' +
            'Відскануйте пакет на столі збирання - і поверніться сюди. ' +
            'Якщо номер набрано помилково - перевірте етикетку.',
    );

    // The other two go through the assembly bench, as a filled holder does.
    await assembleUnits(page, seed, [credited, unwelded]);

    await wedgeScan(page, credited);
    await expect(feedback).toContainText(serialForPeople(credited));
    await expect(feedback).toContainText(`Зараховано: ${welder.full_name}.`);

    // The same label again. The scanner hook drops a repeat inside
    // WEDGE_REPEAT_MS as a trigger held down, so the second read comes after
    // that window, as a person's would; the constant is the hook's own.
    await page.waitForTimeout(WEDGE_REPEAT_MS + 100);
    await wedgeScan(page, credited);
    await expect(feedback).toContainText(
        new RegExp(
            `Цей номер уже відсканований на цьому етапі о \\d{2}:\\d{2}, ${literal(welder.full_name)}\\. ` +
                'Якщо це інший акумулятор - скануйте його власну етикетку; ' +
                'якщо цей пішов на переробку - бригадир відкриває його на повторний прохід\\.',
        ),
    );

    // Soldering, same PC profile and so the same kiosk cookie: a unit that was
    // assembled and never welded is refused.
    await page.goto(`/station/${solder.code}`);
    await expect(header).toContainText(solder.label);
    // Nobody holds the soldering table: its work area is the table's one code
    // until the first scan («СК-17», «СК-23»).
    await expect(page.getByRole('region', { name: 'Код столу' })).toBeVisible();
    await wedgeScan(page, unwelded);
    await expect(feedback).toContainText(serialForPeople(unwelded));
    await expect(feedback).toContainText('Цей виріб ще не зварений. Спершу зварювання.');

    await welderPhone.context().close();
});
