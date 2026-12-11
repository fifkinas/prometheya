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
 * What a management account without Telegram is told («СК-53»): the bot binds
 * only by the ticket the door mints after the password, so the way there is
 * the sign-in form.
 */
export const TELEGRAM_BY_THE_DOOR =
    'Підключіть Telegram: увійдіть ще раз зі своїм номером і паролем - сайт дасть кнопку Telegram.';

/**
 * A `?start=…` link.
 *
 * The payload in use is `lnk_<ticket>`: the cabinet's ticket binds a worker's
 * chat. A management account binds by the door's own `bind_<ticket>` link,
 * which the server builds whole. Opaque to this function.
 */
export function botStartLink(payload: string): string {
    return `${TELEGRAM_BOT_URL}?start=${encodeURIComponent(payload)}`;
}

/** The same link for the installed app rather than the web client. */
export function botAppLink(payload: string): string {
    return `tg://resolve?domain=${TELEGRAM_BOT}&start=${encodeURIComponent(payload)}`;
}
