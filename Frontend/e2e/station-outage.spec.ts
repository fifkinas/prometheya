import { expect, test } from '@playwright/test';

import { serialForPeople, shortSerial } from '../src/lib/serial.ts';
import {
    assembleUnits,
    literal,
    mintUnits,
    phone,
    readSeed,
    unlockStation,
    wedgeScan,
} from './fixtures.ts';
import { compose } from './stack.ts';

// The station's own sentence (`outboxWords.QUEUED_TEXT`), retyped: importing
// it would load the station's modules, and with them the service-worker
// client, into Node.
const QUEUED_TEXT =
    "Збережено на цьому пристрої - сервер не відповідає. Піде само, коли зв'язок повернеться";

/** The outage the plan's acceptance names (P-32, D9): long enough to queue a burst. */
const OUTAGE_MS = 20_000;

/** The hour on the plant's clock, whatever zone the host runs in. */
function kyivHour(): number {
    const hour = new Intl.DateTimeFormat('en-GB', {
        timeZone: 'Europe/Kyiv',
        hour: '2-digit',
        hourCycle: 'h23',
    }).format(new Date());
    return Number(hour);
}

test('five scans beeped while the backend is down are kept amber, then sent and credited when it is back («СК-20»)', async ({
    page,
    browser,
}) => {
    test.skip(
        kyivHour() < 6,
        'Before 06:00 Kyiv the backend restart frees the table by design (О-9, docs/stations.md:1116), so nobody is credited.',
    );
    test.setTimeout(240_000);
    const seed = readSeed();
    const welder = seed.people.welder;
    const weld = seed.workplaces.weld;

    await unlockStation(page, weld.code, seed.kiosk_password);
    const header = page.locator('header');
    await expect(header).toContainText(weld.label);

    const welderPhone = await phone(browser, welder.cookie);
    await welderPhone.goto(`/w/${weld.code}`);
    await welderPhone.getByRole('button', { name: 'Зайняти стіл' }).click();
    await expect(welderPhone.getByText('Ви за столом', { exact: true })).toBeVisible();
    // Named in the person column since «Р-27» pass 1.
    await expect(
        page.getByRole('region', { name: 'Людина за столом' }).getByText(welder.full_name, {
            exact: true,
        }),
    ).toBeVisible({ timeout: 40_000 });

    const serials = await mintUnits(page, seed, 5);
    expect(serials).toHaveLength(5);
    await assembleUnits(page, seed, serials);

    const feedback = page.getByRole('status').filter({ hasText: 'Останнє сканування' });
    const started = Date.now();
    compose(['stop', 'backend']);
    try {
        for (const serial of serials) {
            await wedgeScan(page, serial);
            await expect(feedback).toContainText(serialForPeople(serial));
            await expect(feedback).toContainText(QUEUED_TEXT);
            await expect(feedback).not.toContainText('Зараховано');
        }
        // Every one of the five is named under the tile, amber, waiting.
        await expect(page.getByText('На цьому пристрої чекають 5 сканів:')).toBeVisible();
        for (const serial of serials) {
            await expect(
                // «№ 17», the sign's space a non-breaking one («З-12»).
                page.getByText(new RegExp(`^№\\s${shortSerial(serial)} · \\d{2}:\\d{2} — очікує$`)),
            ).toBeVisible();
        }
        await expect(header).toContainText('Черга: 5');
        await expect(header).toContainText(/Сервер недоступний з \d{2}:\d{2}/);

        const left = OUTAGE_MS - (Date.now() - started);
        if (left > 0) await page.waitForTimeout(left);
    } finally {
        compose(['start', 'backend']);
    }

    // The beat is answered, the flush sends the five in order, and the last
    // one's line turns green with both times.
    await expect(header).not.toContainText('Черга:', { timeout: 120_000 });
    await expect(page.getByText('На цьому пристрої чекають')).toBeHidden();
    await expect(feedback).toContainText(`Зараховано: ${welder.full_name}.`);
    await expect(feedback).toContainText(/Записано о \d{2}:\d{2} \(надіслано \d{2}:\d{2}\)/);
    await expect(header).not.toContainText('Сервер недоступний');

    // Each of the five is on the server, credited to the welder: a second
    // scan of it is the stage's own «already scanned» refusal naming him.
    for (const serial of serials) {
        const again = await page.request.post('/api/v1/production/scan', {
            data: { serial, workplace_code: weld.code },
        });
        expect(again.status()).toBe(409);
        expect(await again.text()).toMatch(
            new RegExp(
                `уже відсканований на цьому етапі о \\d{2}:\\d{2}, ${literal(welder.full_name)}`,
            ),
        );
    }

    // The welder lets go, as at the end of a shift: `station-scan.spec.ts`
    // runs next on the same stack and starts from a free welding table.
    const released = await welderPhone.request.post('/api/v1/production/release');
    expect(released.status(), await released.text()).toBe(200);

    await welderPhone.context().close();
});
