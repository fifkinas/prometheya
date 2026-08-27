/**
 * What a person may type into the fields that describe a person.
 *
 * There was no validation anywhere. `+380666600007a` was accepted into a phone
 * field and stored, which is a number nobody can dial and a row nothing can
 * normalise afterwards (owner, 27.08.2026). Four fields need rules, and the
 * rules have to be the same in the four screens that edit them — the dossier,
 * a «Люди» card, the registration form and a person's own profile.
 *
 * Two properties everything here has:
 *
 * - **A refusal names its repair.** «Введіть 9 цифр після +380» tells somebody
 *   what to do; «Невірний формат» tells them they are wrong. Every message
 *   here is the first kind.
 * - **It validates a WRITE, never a read.** The plant has years of numbers
 *   typed before any of this existed, and a card that refuses to open because
 *   the phone in it is malformed helps nobody. `null` from a validator means
 *   «acceptable to save»; a string is what to show under the field.
 *
 * The backend mirrors all four in `services/admin_people.py` (and
 * `self_profile.py`, which imports them) — the browser is where the message is
 * nice, not where the rule lives, and every sentence below is word for word
 * the one the server would answer with. Two wordings for one rule is how
 * somebody ends up wondering whether they broke a second thing.
 */

/** The country code the plant does not dial outside of. */
export const PHONE_PREFIX = '+380';

/** How many digits follow it. */
export const PHONE_DIGITS = 9;

/**
 * A phone as it should be stored: `+380XXXXXXXXX`, or empty.
 *
 * Digits are pulled out of whatever was typed — people paste
 * «+38 (066) 660-00-07» out of a messenger, and refusing that would be
 * pedantry. A leading 380 or a leading 0 is understood as the same number
 * written the two other ways Ukrainians write it.
 */
export function normalizePhone(raw: string): string {
    const digits = raw.replace(/\D/g, '');
    if (!digits) return '';
    return `${PHONE_PREFIX}${subscriberDigits(digits).slice(0, PHONE_DIGITS)}`;
}

/**
 * The digits that follow the country code, however the number was written.
 *
 * Kept apart from `normalizePhone` because that one truncates and this one
 * must not: a tenth digit is a typo to name, not a character to drop. The
 * server counts the same way (`normalized_phone`, `len(tail) != PHONE_DIGITS`),
 * so a number the field accepts is a number the save accepts.
 */
function subscriberDigits(digits: string): string {
    if (digits.startsWith('380')) return digits.slice(3);
    if (digits.startsWith('80')) return digits.slice(2);
    if (digits.startsWith('0')) return digits.slice(1);
    return digits;
}

/**
 * What to show under a phone field, or null when there is nothing to say.
 *
 * Empty is valid: a worker with no phone is an ordinary worker, and the field
 * exists so somebody CAN sign in from their own handset, not so everybody must.
 */
export function phoneError(raw: string): string | null {
    const trimmed = raw.trim();
    if (!trimmed) return null;

    const digits = trimmed.replace(/\D/g, '');
    if (!digits) return 'Телефон складається з цифр';

    const tail = subscriberDigits(digits);
    if (tail.length !== PHONE_DIGITS) {
        return `Введіть ${PHONE_DIGITS} цифр після ${PHONE_PREFIX} — зараз ${tail.length}`;
    }
    return null;
}

/**
 * An address that could receive mail, or null.
 *
 * Deliberately loose: one @, something either side of it, and a dot in the
 * domain. The strict grammar accepts addresses no mail server here will ever
 * see and rejects ones that work, and the only real test of an address is
 * sending to it.
 */
export function emailError(raw: string): string | null {
    const trimmed = raw.trim();
    if (!trimmed) return null;
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(trimmed)) {
        return 'Пошта має виглядати як ivan@example.com';
    }
    return null;
}

/**
 * A full name, which here means at least a surname and a first name.
 *
 * Two words is the floor rather than three: «Іваненко Іван» is a complete
 * enough name to find a person by, and half the plant's cards were entered
 * without a patronymic. One word is a nickname, and the roster sorts by
 * surname — a card with no surname sorts nowhere.
 *
 * Empty and one-word get the same sentence, because they are the same missing
 * thing to the person reading it, and because it is the sentence
 * `normalized_full_name` answers with.
 */
export function fullNameError(raw: string): string | null {
    if (raw.trim().split(/\s+/).filter(Boolean).length < 2) {
        return 'Вкажіть прізвище та ім’я працівника';
    }
    return null;
}

/**
 * The payroll number: digits, and nothing else.
 *
 * It is what a worker types on a phone keypad to sign in, and what is printed
 * on a label. A letter in it is a card nobody can sign into.
 */
export function uniqueCodeError(raw: string): string | null {
    const trimmed = raw.trim();
    if (!trimmed) return 'Вкажіть табельний номер';
    if (!/^\d+$/.test(trimmed)) return 'Табельний номер має складатися лише з цифр';
    // Zero is not a locker anybody has. `normalized_worker_code` refuses it
    // too, and it is worth its own sentence: «000» looks like a typed number
    // and reads to the server as none.
    if (Number(trimmed) === 0) return 'Табельний номер має бути більшим за нуль';
    return null;
}

/** Everything a `uniqueCode` field should let through as it is typed. */
export function digitsOnly(raw: string): string {
    return raw.replace(/\D/g, '');
}

/**
 * The first message among several fields, or null when they are all acceptable.
 *
 * Forms save all of a card at once, so the button asks one question — «is any
 * of this unsaveable» — and the fields carry their own messages underneath.
 */
export function firstError(...errors: (string | null)[]): string | null {
    return errors.find((error) => error !== null) ?? null;
}
