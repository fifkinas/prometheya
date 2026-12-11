/**
 * Fragments of server error text the login screens branch on.
 *
 * Matching on a message is a compromise, not a design: these routes answer
 * with a bare `detail` string, and the alternative — an error code the backend
 * does not currently send — is a change to every caller of every auth route.
 * What the compromise cannot survive is the same literal copied into three
 * files, because the strings are Ukrainian UI text and will be reworded. They
 * live here so a reword is one edit and a failed match is one grep away.
 *
 * Each is a short, distinctive fragment rather than the whole sentence: the
 * wording around it is allowed to change without silently disarming a branch.
 */

// MANAGEMENT_DOOR_MARKER lived here, naming the «Вхід для керівництва»
// button. There is one login screen now and it asks /auth/identify first, so
// nothing reaches /auth/login holding a management contact and there is no
// second door to be redirected to. The 403 that route still raises is now a
// sentence a person can act on by itself, and it is shown as one.

// TELEGRAM_UNLINKED_MARKER lived here, for «Telegram не прив'язано!». Since
// «СК-53» the door checks the password first and answers an account with no
// chat with the bind link, so that sentence is never sent.

/**
 * `foreman_service` 502: a chat id exists, Telegram refused to deliver to it
 * (deleted chat, a blocked bot). The person opens the bot, presses «Start» and
 * signs in again.
 */
export const TELEGRAM_UNDELIVERABLE_MARKER = 'Не вдалося надіслати повідомлення в Telegram';
