import { expect, test, type Browser, type Page } from '@playwright/test';

import { OCCUPIED_COPY } from '../src/features/workplace/occupiedCopy.ts';
import { barePhone, desk, phone, readSeed, unlockStation } from './fixtures.ts';
import { BASE_URL, type Person, type SeedState } from './stack.ts';

/**
 * «СК-44»: the one door into the product — a station draws its table's one
 * code, and a phone that opens the code's link is signed in AND seated
 * («СК-23»). Nothing here is mocked: the real backend, Redis and `/ws` of
 * docker-compose.e2e.yml. The spec reads the code the way a camera would, off
 * the station itself: the `new_table_qr` frames on the station page's own
 * socket, the newest one right before a phone opens `/?session=<sid>` (an
 * unscanned code lives 60 s and is redrawn every 30 s).
 *
 * One station screen for the three cases, run serially: a table code is a
 * property of one screen's socket, the third case needs the table the first
 * one seated somebody at, and the kiosk unlock is rate-limited per address
 * for the whole suite. The table and the four people are this spec's own
 * (`door*` in scripts/e2e_seed.py); it leaves the table free.
 */

/** The sentence the server sends (`Backend/services/table_login.py`), as the phone shows it. */
const CODE_USED = 'Код уже використано - відскануйте новий код з екрана';

/** What the station draws when a phone sat down (`features/stations/stationLogin.ts`). */
const seatedLine = (name: string): string => `Вхід виконано — ${name} за столом`;

interface Frame {
    type?: unknown;
    session_id?: unknown;
    seated?: unknown;
    workplace_code?: unknown;
    worker_full_name?: unknown;
}

/** Every JSON frame the station page's sockets receive, in order of arrival. */
function recordFrames(page: Page): Frame[] {
    const frames: Frame[] = [];
    page.on('websocket', (socket) => {
        if (new URL(socket.url()).pathname !== '/ws') return;
        socket.on('framereceived', ({ payload }) => {
            if (typeof payload !== 'string') return;
            try {
                frames.push(JSON.parse(payload) as Frame);
            } catch {
                // Not a JSON frame; the station's protocol has none such.
            }
        });
    });
    return frames;
}

/** The index of the newest `new_table_qr` frame at or after `from`, or -1. */
function newestCodeIndex(frames: Frame[], from = 0): number {
    for (let i = frames.length - 1; i >= from; i -= 1) {
        const frame = frames[i];
        if (frame?.type === 'new_table_qr' && typeof frame.session_id === 'string') return i;
    }
    return -1;
}

/** The code on the station's screen now: the newest frame, waited for if none came yet. */
async function codeOnScreen(frames: Frame[], from = 0): Promise<string> {
    await expect.poll(() => newestCodeIndex(frames, from)).toBeGreaterThanOrEqual(0);
    return frames[newestCodeIndex(frames, from)]?.session_id as string;
}

function codeLink(sessionId: string): string {
    return `/?session=${sessionId}`;
}

/** The seat screen hands over to the cabinet on its own; the «Стіл» card then names the table. */
async function expectSeatedInCabinet(device: Page, label: string): Promise<void> {
    const tablePage = device.getByRole('dialog', { name: `Стіл · ${label}` });
    await expect(tablePage).toBeVisible();
    await tablePage.getByRole('button', { name: 'Назад' }).click();
    const card = device.getByRole('region', { name: 'Стіл' });
    await expect(card).toContainText(label);
    await expect(card.getByRole('button', { name: 'Звільнити стіл' })).toBeVisible();
}

/** «Звільнити стіл» from the phone's own card, and the card saying so. */
async function releaseFromCard(device: Page): Promise<void> {
    const card = device.getByRole('region', { name: 'Стіл' });
    await card.getByRole('button', { name: 'Звільнити стіл' }).click();
    await expect(card.getByRole('heading', { name: 'Ви зараз не за столом' })).toBeVisible();
}

/** The safety net: whatever a failed case left seated is let go through the person's own cookie. */
async function releaseQuietly(browser: Browser, person: Person): Promise<void> {
    const device = await phone(browser, person.cookie);
    try {
        await device.request.post(`${BASE_URL}/api/v1/production/release`);
    } finally {
        await device.context().close();
    }
}

test.describe.configure({ mode: 'serial' });

test.describe('the table code signs a phone in and seats it, on the real stack', () => {
    let seed: SeedState;
    let station: Page;
    let frames: Frame[];
    /** Phone A of the first case, still seated for the third. */
    let seatedPhone: Page | null = null;

    test.beforeAll(async ({ browser }) => {
        seed = readSeed();
        station = await desk(browser);
        // Before the page opens, so the first code is not missed.
        frames = recordFrames(station);
        await unlockStation(station, seed.workplaces.door.code, seed.kiosk_password);
        // A free table that has done nothing yet: the code is the whole work area.
        await expect(
            station
                .getByRole('region', { name: 'Код столу' })
                .getByText(`Стіл «${seed.workplaces.door.label}» вільний`, { exact: true }),
        ).toBeVisible();
    });

    test.afterAll(async ({ browser }) => {
        await seatedPhone?.context().close();
        await releaseQuietly(browser, seed.people.door_seated);
        await releaseQuietly(browser, seed.people.door_new);
        await station.context().close();
    });

    test('a signed-in phone opens the code and is seated; the station names it and draws the next code', async ({
        browser,
    }) => {
        const table = seed.workplaces.door;
        const person = seed.people.door_seated;

        const device = await phone(browser, person.cookie);
        seatedPhone = device;
        const mark = frames.length;
        const sid = await codeOnScreen(frames);
        await device.goto(codeLink(sid));

        // Both at once: the station's line lives six seconds, the phone's
        // seat screen one and a half before it hands over to the cabinet.
        await Promise.all([
            expect(
                device.getByRole('heading', { name: `Ви за столом «${table.label}»` }),
            ).toBeVisible(),
            expect(
                station.getByText(seatedLine(person.full_name), { exact: true }).first(),
            ).toBeVisible(),
        ]);
        await expectSeatedInCabinet(device, table.label);

        // On the station's socket: the first claim, the seat, and a new code.
        const after = frames.slice(mark);
        const claimed = after.findIndex((f) => f.type === 'qr_claimed' && f.session_id === sid);
        // The frame names the table, not the code: it is the first after the claim.
        const success = after.findIndex((f, i) => i > claimed && f.type === 'auth_success');
        expect(claimed, 'the station heard the first claim').toBeGreaterThanOrEqual(0);
        expect(success, 'the station heard the seat').toBeGreaterThanOrEqual(0);
        expect(after[success]).toMatchObject({
            seated: true,
            workplace_code: table.code,
            worker_full_name: person.full_name,
        });
        const next = await codeOnScreen(frames, mark + success + 1);
        expect(next).not.toBe(sid);

        // The table is taken, so the code moved behind «QR входу» — and it is there.
        await station.getByRole('button', { name: 'QR входу' }).click();
        const window = station.getByRole('dialog', { name: `Вхід за стіл «${table.label}»` });
        await expect(
            window
                .getByRole('region', { name: 'Код столу' })
                .getByText('Код оновлюється сам', { exact: true }),
        ).toBeVisible();
        // The footer's «Закрити», not the corner's icon of the same name.
        await window.getByText('Закрити', { exact: true }).click();
        await expect(window).toBeHidden();
    });

    test('a code belongs to the one device that took it first', async ({ browser }) => {
        const table = seed.workplaces.door;
        const occupant = seed.people.door_seated;

        // Phone A at the occupied table: signed in, not seated, and the code
        // stays this device's so «Пересісти сюди» can come back with it.
        const holder = await phone(browser, seed.people.door_holder.cookie);
        const sid = await codeOnScreen(frames);
        await holder.goto(codeLink(sid));
        const question = holder.getByRole('dialog', { name: OCCUPIED_COPY.title(table.label) });
        await expect(question).toBeVisible();
        await expect(question).toContainText(occupant.full_name);

        // Phone B on the same link while A holds it open.
        const late = await phone(browser, seed.people.door_late.cookie);
        await late.goto(codeLink(sid));
        await expect(late.getByRole('alert')).toHaveText(CODE_USED);

        await late.context().close();
        await holder.context().close();

        // The first case's person lets go from their own phone; the station
        // turns back into the free table's code.
        if (!seatedPhone) throw new Error('the first case left no seated phone');
        await releaseFromCard(seatedPhone);
        await seatedPhone.context().close();
        seatedPhone = null;
        await expect(
            station.getByText(`Стіл «${table.label}» вільний`, { exact: true }),
        ).toBeVisible({ timeout: 40_000 });
    });

    test('a phone with no cookie signs in by its number and is seated as its first phone', async ({
        browser,
    }) => {
        const table = seed.workplaces.door;
        const person = seed.people.door_new;
        if (!person.phone) throw new Error('the seed gave the cookie-less person no phone');

        const device = await barePhone(browser);
        const sid = await codeOnScreen(frames);
        await device.goto(codeLink(sid));

        // The one field.
        await expect(device.getByRole('heading', { name: 'Вхід у систему' })).toBeVisible();
        await device.getByLabel('Номер телефону').fill(person.phone);
        await device.getByRole('button', { name: 'Далі' }).click();

        // «СК-30»: nobody has vouched for a phone of this person yet, so this
        // one is trusted on first use — signed in and seated in one step.
        await Promise.all([
            expect(
                device.getByRole('heading', { name: `Ви за столом «${table.label}»` }),
            ).toBeVisible(),
            expect(
                station.getByText(seatedLine(person.full_name), { exact: true }).first(),
            ).toBeVisible(),
        ]);
        const cookies = (await device.context().cookies(BASE_URL)).map((c) => c.name);
        expect(cookies).toEqual(expect.arrayContaining(['worker_code', 'worker_device']));
        await expectSeatedInCabinet(device, table.label);

        await releaseFromCard(device);
        await device.context().close();
        await expect(
            station.getByText(`Стіл «${table.label}» вільний`, { exact: true }),
        ).toBeVisible({ timeout: 40_000 });
    });
});
