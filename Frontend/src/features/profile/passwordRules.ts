/**
 * What both password forms in the application agree about.
 *
 * There are two — the curtain a director-issued password raises
 * (`App/PasswordChangeGate`) and the card in «Мій профіль» → «Налаштування»
 * («Р-10») — and they call the same route, so they may not disagree about what
 * that route will accept. Kept here rather than copied into the second screen:
 * two copies of a length floor drift the first time one of them is corrected.
 */

/**
 * The backend's own floor (`core/passwords.py`, «M2-20k», 03.10.2026): eight
 * characters at the next set or change. A password already set keeps
 * signing in whatever its length — only a new one meets this.
 */
export const MIN_PASSWORD_LENGTH = 8;

/** The server's own sentence, word for word, so the two never disagree. */
export const PASSWORD_TOO_SHORT = `Пароль має містити щонайменше ${MIN_PASSWORD_LENGTH} символів.`;

/** bcrypt's input limit, the same cap `/foreman/change-pin` enforces. */
export const MAX_PASSWORD_LENGTH = 72;

/**
 * The first thing wrong with what has been typed, or `null`.
 *
 * `sameAsLabel` is the only thing the two screens say differently, and it is
 * the word for the password being replaced: the curtain is replacing a
 * «тимчасовий» one somebody read aloud, the card a «поточний» one nobody but
 * its owner knows.
 */
export function passwordFormError(
    next: string,
    repeat: string,
    current: string,
    sameAsLabel: string,
): string | null {
    if (next.length < MIN_PASSWORD_LENGTH) return PASSWORD_TOO_SHORT;
    if (next !== repeat) return 'Паролі не збігаються.';
    if (next === current) return `Новий пароль має відрізнятися від ${sameAsLabel}.`;
    return null;
}
