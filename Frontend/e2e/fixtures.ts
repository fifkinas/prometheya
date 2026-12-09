import { devices, expect, type Browser, type BrowserContext, type Page } from '@playwright/test';

import { BASE_URL, compose, type SeedState } from './stack.ts';

export { readSeed } from './stack.ts';

/** What a context made by hand needs from the config's `use` block. */
const CONTEXT_DEFAULTS = {
    baseURL: BASE_URL,
    locale: 'uk-UA',
    timezoneId: 'Europe/Kyiv',
    serviceWorkers: 'block',
} as const;

/** The gate's sentence for a browser that holds no kiosk cookie yet. */
export const STATION_LOCKED = 'Стіл заблоковано. Введіть пароль планшета.';

/** Put a seeded session on a context, the cookie a real login would have set. */
export async function signIn(context: BrowserContext, cookie: string): Promise<void> {
    await context.addCookies([
        { name: 'worker_code', value: cookie, url: BASE_URL, httpOnly: true, sameSite: 'Lax' },
    ]);
}

/** A worker's phone, signed in as that worker. */
export async function phone(browser: Browser, cookie: string): Promise<Page> {
    const page = await barePhone(browser);
    await signIn(page.context(), cookie);
    return page;
}

/** A phone nobody has signed in on: no session cookie, no device cookie («СК-44»). */
export async function barePhone(browser: Browser): Promise<Page> {
    const context = await browser.newContext({ ...devices['Pixel 7'], ...CONTEXT_DEFAULTS });
    return context.newPage();
}

/** An office browser, signed in when a cookie is given. */
export async function desk(browser: Browser, cookie?: string): Promise<Page> {
    const context = await browser.newContext({
        ...devices['Desktop Chrome'],
        ...CONTEXT_DEFAULTS,
        viewport: { width: 1366, height: 900 },
    });
    if (cookie) await signIn(context, cookie);
    return context.newPage();
}

/**
 * Every 2FA confirm token the backend has delivered so far, oldest first.
 *
 * The stack has no bot, so under `E2E_2FA_TO_LOG` (core/e2e_two_factor.py) the
 * backend writes the token Telegram would have carried into its own log, one
 * `[E2E 2FA] chat=… confirm_token=…` line per login. Reading it takes the
 * stack's `docker compose logs` — the stack's stand-in for holding the phone.
 */
export function confirmTokens(): string[] {
    const out = compose(['logs', '--no-color', '--no-log-prefix', 'backend'], {}, true);
    return [...out.matchAll(/\[E2E 2FA\] chat=\S+ confirm_token=([A-Za-z0-9_-]+)/g)].map(
        (match) => match[1] ?? '',
    );
}

/**
 * Sign in as the seeded director the way a person does («CI-2»): the email on
 * the one-field screen, the password, then the Telegram step — the confirm
 * token read from the backend's log and spent on the same
 * `/foreman/confirm-auth` route the bot's fallback uses. The screen's own poll
 * then mints the cookie; this returns once the browser holds it.
 */
export async function loginAsDirector(page: Page, seed: SeedState): Promise<void> {
    await page.goto('/');
    await page.getByRole('button', { name: 'Увійти за допомогою email' }).click();
    await page.getByLabel('Електронна пошта').fill(seed.admin_contact);
    await page.getByRole('button', { name: 'Далі' }).click();

    const delivered = confirmTokens().length;
    await page.getByLabel('Пароль', { exact: true }).fill(seed.admin_password);
    await page.getByRole('button', { name: 'Увійти', exact: true }).click();
    await expect(page.getByText('Натисніть кнопку в Telegram, щоб завершити вхід.')).toBeVisible();

    // The token this login sent, not an older one: the log keeps every run's.
    let token = '';
    await expect
        .poll(() => {
            token = confirmTokens()[delivered] ?? '';
            return token;
        })
        .not.toBe('');
    const confirmed = await page.request.post(`/api/v1/foreman/confirm-auth/${token}`);
    expect(confirmed.status(), await confirmed.text()).toBe(200);

    await expect
        .poll(async () =>
            (await page.context().cookies(BASE_URL)).some((c) => c.name === 'worker_code'),
        )
        .toBe(true);
}

/** Open a station in a browser with no kiosk cookie and unlock it the brigadier's way. */
export async function unlockStation(page: Page, code: string, password: string): Promise<void> {
    await page.goto(`/station/${code}`);
    await expect(page.getByRole('alert')).toHaveText(STATION_LOCKED);
    await page.getByLabel('Пароль планшета').fill(password);
    await page.getByRole('button', { name: 'Розблокувати' }).click();
    await expect(page.getByText(STATION_LOCKED)).toBeHidden();
}

/**
 * A barcode scanner in keyboard-wedge mode: the digits, then Enter, all well
 * inside the 120 ms a healthy scanner keeps between two keys, so the station
 * takes it without calling the scanner slow («СК-6»).
 */
export async function wedgeScan(page: Page, serial: string): Promise<void> {
    await page.keyboard.type(serial);
    await page.keyboard.press('Enter');
}

/**
 * Mint units the way the assembly table does, through the station's own route
 * and the kiosk cookie `page` holds. Since «П-1» a minted serial is a blank —
 * it stands at «надруковано» until somebody scans the filled holder — so a
 * spec that wants packs passes what this returns to `assembleUnits`.
 */
export async function mintUnits(page: Page, seed: SeedState, quantity: number): Promise<string[]> {
    const response = await page.request.post('/api/v1/production/units', {
        data: {
            workplace_code: seed.workplaces.assembly.code,
            battery_id: seed.battery.id,
            quantity,
        },
    });
    expect(response.status(), await response.text()).toBe(200);
    const body = (await response.json()) as { data: { units: { serial: string }[] } };
    return body.data.units.map((unit) => unit.serial);
}

/**
 * Scan each serial on the assembly table — the one bench where a blank becomes
 * a pack. Nobody has to be bound: the event is written either way, credited to
 * nobody, which is the state a spec about stages wants anyway.
 */
export async function assembleUnits(page: Page, seed: SeedState, serials: string[]): Promise<void> {
    for (const serial of serials) {
        const response = await page.request.post('/api/v1/production/scan', {
            data: { serial, workplace_code: seed.workplaces.assembly.code },
        });
        expect(response.status(), await response.text()).toBe(200);
    }
}

/** A name put into a RegExp as the literal it is. */
export function literal(text: string): string {
    return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}
