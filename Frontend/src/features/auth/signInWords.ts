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
    'Екран столу не показує код? Увійдіть паролем для столу чи бейджем або покличте бригадира.';

/** E4: the worker's door found nobody with this number. */
export const NUMBER_NOT_FOUND =
    'Сайт не знайшов цей номер. Перевірте цифри. Якщо все правильно - зверніться до бригадира або у відділ кадрів.';

/** E9: the link to `/help`, which opens without a sign-in. */
export const HELP_LINK = 'Не входить - що робити?';

/** E10: under «Увійти паролем», where a person may not have one yet. */
export const WHERE_THE_TABLE_PASSWORD_IS_SET =
    'Пароль для столу задають у «Мій профіль» на телефоні або у відділі кадрів.';

/*
 * The one road to a password («СК-54», P-187.4): a keeper opens the hour and
 * reads the code, and the person sets the password on the site. The same for
 * a partner and a plant account. `Backend/tests/test_first_password_road.py`
 * holds these to the design's words.
 */

/** The reset's confirm: the one next step, the same for everybody. */
export const RESET_NEXT_STEP =
    'Після скидання картка покаже код: прочитайте його людині, і вона придумає новий пароль на сайті.';

/** Under the code on the card: who may hear it. */
export const CODE_READ_RULE =
    'Читайте код лише людині, яку впізнаєте: особисто або знайомим голосом.';

/** The promotion screen of a phone that stayed signed in (D20). */
export const PROMOTED_SET_IT_HERE =
    'Вас підвищено: тепер ви входите за паролем. Придумайте його тут. Код вам прочитає керівник зміни або директор.';

/** The uniform «Потрібен код з екрана столу» screen, for every number known or not (D1, D22). */
export const OFFICE_WITHOUT_PASSWORD =
    'Працюєте в офісі й входите за паролем? Перевірте номер. Якщо він правильний, пароля зараз немає: керівник зміни або директор відкриє вам вікно для нового пароля і прочитає код. Вхід з дому за паролем - лише для працівників цеху.';
