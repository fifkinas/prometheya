import { expect, test } from '@playwright/test';

import { phone, readSeed } from './fixtures.ts';

/**
 * REFRESH_MS in src/features/workplace/WorkplaceBindScreen.tsx: the phone's
 * `refetchInterval`, the only thing that tells a displaced worker's phone.
 * Copied, not imported: it is private to a component file, and importing that
 * file would load the whole screen into the test runner. Change both or neither.
 */
const PHONE_POLL_MS = 30_000;
/** One full poll, plus room for the request and the render. */
const DISPLACED_TIMEOUT_MS = PHONE_POLL_MS + 15_000;

test('the phone names the person at the table before it offers to displace them', async ({
    browser,
}) => {
    const seed = readSeed();
    const table = seed.workplaces.bind;
    const { holder, taker } = seed.people;

    // Worker A takes the free table.
    const holderPhone = await phone(browser, holder.cookie);
    await holderPhone.goto(`/w/${table.code}`);
    await holderPhone.getByRole('button', { name: 'Зайняти стіл' }).click();
    await expect(holderPhone.getByText('Ви за столом', { exact: true })).toBeVisible();

    // Worker B scans the same QR. A is named on the card, and nothing on the
    // screen offers to displace anybody yet.
    const takerPhone = await phone(browser, taker.cookie);
    await takerPhone.goto(`/w/${table.code}`);
    await expect(takerPhone.getByText('Зараз за столом', { exact: true })).toBeVisible();
    await expect(takerPhone.getByText(holder.full_name, { exact: true })).toBeVisible();
    await expect(takerPhone.getByRole('button', { name: 'Пересісти сюди' })).toHaveCount(0);

    // «Зайняти стіл» on a held table opens the dialog: A's name, the
    // consequence, and only then the button.
    await takerPhone.getByRole('button', { name: 'Зайняти стіл' }).click();
    const dialog = takerPhone.getByRole('dialog', { name: `Стіл «${table.label}» зайнятий` });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByText(holder.full_name, { exact: true })).toBeVisible();
    await expect(dialog).toContainText(
        'Якщо пересядете сюди, сканування на цьому столі зараховуватимуться вам.',
    );
    const displace = dialog.getByRole('button', { name: 'Пересісти сюди' });
    await expect(displace).toBeVisible();
    const reading = await dialog.innerText();
    const nameAt = reading.indexOf(holder.full_name);
    expect(nameAt).toBeGreaterThanOrEqual(0);
    expect(nameAt).toBeLessThan(reading.indexOf('Пересісти сюди'));

    await displace.click();
    await expect(takerPhone.getByText('Ви за столом', { exact: true })).toBeVisible();
    await expect(takerPhone.getByText(taker.full_name, { exact: true })).toBeVisible();

    // A's phone, untouched since: its own poll brings the news, and the table
    // is shown as B's, with the button to take it back.
    await holderPhone.bringToFront();
    await expect(holderPhone.getByText('Ви за столом', { exact: true })).toBeHidden({
        timeout: DISPLACED_TIMEOUT_MS,
    });
    await expect(holderPhone.getByText('Зараз за столом', { exact: true })).toBeVisible();
    await expect(holderPhone.getByText(taker.full_name, { exact: true })).toBeVisible();
    await expect(holderPhone.getByRole('button', { name: 'Зайняти стіл' })).toBeVisible();

    await holderPhone.context().close();
    await takerPhone.context().close();
});
