/**
 * The worker sign-in sentences the phone draws itself («СК-55», P-187.6).
 *
 * Each one is the server's own sentence, kept here for an answer that came
 * without one, so the screen never says less than the server would. The
 * server's copies: `auth_service.SCREEN_GONE` (E1) and
 * `auth_service.NUMBER_NOT_FOUND` (E4). `Backend/tests/test_sign_in_words.py`
 * holds both sides to the same words.
 */

/** E1: the table's screen is dark or deaf, so it shows no fresh code to scan. */
export const SCREEN_SHOWS_NO_CODE =
    'Екран стола не показує код? Увійдіть паролем для стола чи бейджем або покличте бригадира.';

/** E4: the worker's door found nobody with this number. */
export const NUMBER_NOT_FOUND =
    'Сайт не знайшов цей номер. Перевірте цифри. Якщо все правильно - зверніться до бригадира або у відділ кадрів.';

/** E9: the link to `/help`, which opens without a sign-in. */
export const HELP_LINK = 'Не входить - що робити?';

/** E10: under «Увійти паролем», where a person may not have one yet. */
export const WHERE_THE_TABLE_PASSWORD_IS_SET =
    'Пароль для стола задають у «Мій профіль» на телефоні або у відділі кадрів.';
