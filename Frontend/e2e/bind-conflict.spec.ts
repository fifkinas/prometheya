import { expect, test } from '@playwright/test';

import { phone, readSeed } from './fixtures.ts';

/**
 * HANDOVER_MS in src/features/workplace/WorkplaceBindScreen.tsx: how long the
 * card stays up before the bind hands the phone over to the cabinet («М-5»).
 */
const HANDOVER_MS = 1200;
/**
 * The cabinet's own refetchInterval in src/MobileAuth/components/Dashboard.tsx.
 * Once a bind has taken the phone to the cabinet, that poll — not the bind
 * screen's — is what tells a displaced worker the table is no longer theirs.
 * Copied, not imported: both constants are private to their component files,
 * and importing either would load a whole screen into the test runner. Change
 * both or neither.
 */
const CABINET_POLL_MS = 30_000;
/** One full poll, plus room for the request and the render. */
const DISPLACED_TIMEOUT_MS = CABINET_POLL_MS + 15_000;

test('the phone names the person at the table before it offers to displace them', async ({
    browser,
}) => {
    const seed = readSeed();
    const table = seed.workplaces.bind;
    const { holder, taker } = seed.people;

    // Worker A takes the free table. The card names it for a moment, and then
    // the bind carries the phone into the cabinet, where the table's own page
    // opens over «Сьогодні» («Р-27» pass 2; until then a «Стіл» tab).
    const holderPhone = await phone(browser, holder.cookie);
    await holderPhone.goto(`/w/${table.code}`);
    await holderPhone.getByRole('button', { name: 'Зайняти стіл' }).click();
    await expect(holderPhone.getByText('Ви за столом', { exact: true })).toBeVisible();
    await holderPhone.waitForURL(/\/cabinet/, { timeout: HANDOVER_MS + 15_000 });
    await expect(holderPhone.getByRole('dialog', { name: `Стіл · ${table.label}` })).toBeVisible();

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

    // Displacing is a bind like any other, so B is handed over in turn — and
    // the page it lands on names the table B now holds.
    await displace.click();
    await expect(takerPhone.getByText('Ви за столом', { exact: true })).toBeVisible();
    await takerPhone.waitForURL(/\/cabinet/, { timeout: HANDOVER_MS + 15_000 });
    const takerTable = takerPhone.getByRole('dialog', { name: `Стіл · ${table.label}` });
    await expect(takerTable).toBeVisible();
    await expect(takerTable.getByRole('heading', { name: table.label, exact: true })).toBeVisible();

    // A's phone has been on the table's page since its own bind, and no
    // channel pushes to it: the cabinet's poll brings the news, and the page
    // then says A is at no table and offers the way to another.
    await holderPhone.bringToFront();
    await expect(
        holderPhone
            .getByRole('dialog', { name: 'Стіл' })
            .getByRole('heading', { name: 'Ви зараз не за столом' }),
    ).toBeVisible({ timeout: DISPLACED_TIMEOUT_MS });

    // Scanning the sticker again is how a displaced worker comes back to the
    // table: it now reads as B's, with the button to take it back.
    await holderPhone.goto(`/w/${table.code}`);
    await expect(holderPhone.getByText('Зараз за столом', { exact: true })).toBeVisible();
    await expect(holderPhone.getByText(taker.full_name, { exact: true })).toBeVisible();
    await expect(holderPhone.getByRole('button', { name: 'Зайняти стіл' })).toBeVisible();

    await holderPhone.context().close();
    await takerPhone.context().close();
});
