/**
 * The plant's auth bot, in one place.
 *
 * The username was copied into four files, and it is the half of a deep link
 * that cannot be wrong: a typo does not fail loudly, it opens Telegram search
 * for a bot that does not exist. It is a public handle, not a secret, so it
 * stays a constant rather than becoming a build variable nobody remembers to
 * set on the runner.
 */
export const TELEGRAM_BOT = 'prometeya_auth_Bot';

/** Where «Відкрити Telegram-бота» goes when there is nothing to hand it. */
export const TELEGRAM_BOT_URL = `https://t.me/${TELEGRAM_BOT}`;

/**
 * A `?start=…` link.
 *
 * The two payloads in use are a payroll number, which the person could type
 * themselves, and `lnk_<ticket>`, which they could not: it stands in for a
 * payroll number the browser is deliberately never told. The cabinet's ticket
 * binds a worker's chat; the one `/auth/identify` gives a management contact
 * only saves the typing. Both are opaque to this function.
 */
export function botStartLink(payload: string): string {
    return `${TELEGRAM_BOT_URL}?start=${encodeURIComponent(payload)}`;
}

/** The same link for the installed app rather than the web client. */
export function botAppLink(payload: string): string {
    return `tg://resolve?domain=${TELEGRAM_BOT}&start=${encodeURIComponent(payload)}`;
}
