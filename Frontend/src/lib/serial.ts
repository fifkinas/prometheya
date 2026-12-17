/**
 * The pack number in its two forms («З-12», 31.10.2026, owner card «В-52 ★ a»).
 *
 * The machine keeps ten digits — the database, the QR, the wedge path, the scan
 * patterns (`scans.ts` still classifies a read by its length). A person reads
 * and types the short form, the same number without its leading zeros:
 * «№ 2808» for `0000002808`. Safe because Luhn ignores leading zeros (a zero
 * doubled is still zero): «2808» carries its own check digit, and a typed
 * «2808» left-padded to ten is checked exactly as the ten digits are.
 *
 * The twin of `Backend/core/serials.py` (`short_serial`, `pad_serial`,
 * `serial_for_people`); the two must agree digit for digit.
 */

/** `SERIAL_RE` in `core/serials.py`: the ten digits the label's QR carries. */
export const SERIAL_RE = /^[0-9]{10}$/;

const SERIAL_DIGITS = 10;

/** The diagnostic label's number: ten zeros have no short form. */
const ALL_ZERO = '0'.repeat(SERIAL_DIGITS);

/** One to ten ASCII digits — what a person may type once spaces and «№» are gone. */
const TYPED_RE = /^[0-9]{1,10}$/;

/** The server's sentence for typed text that is not a number (`NOT_A_SERIAL`). */
export const NOT_A_SERIAL = 'Серійний номер - це десять цифр з етикетки виробу.';

/** The server's sentence for a wrong check digit (`BAD_CHECK_DIGIT`). */
export function badCheckDigit(typed: string): string {
    return `Номер ${typed} не пройшов перевірку контрольної цифри. Відскануйте етикетку ще раз або введіть номер уважно.`;
}

/** The Luhn check digit of a string of digits, as `luhn_digit` computes it. */
export function luhnDigit(body: string): string {
    if (!/^[0-9]+$/.test(body)) throw new Error(`luhnDigit needs ASCII digits, got ${body}`);
    let total = 0;
    for (let position = 0; position < body.length; position++) {
        let digit = Number(body[body.length - 1 - position]);
        if (position % 2 === 0) {
            digit *= 2;
            if (digit > 9) digit -= 9;
        }
        total += digit;
    }
    return String((10 - (total % 10)) % 10);
}

/** Ten ASCII digits whose last one is the Luhn digit of the first nine. */
export function isWellformedSerial(text: string): boolean {
    return SERIAL_RE.test(text) && luhnDigit(text.slice(0, -1)) === text.slice(-1);
}

/**
 * The ten digits without their leading zeros: `0000002808` → `2808`.
 *
 * Only a real serial has one: ten zeros would shorten to nothing, and nothing
 * is never minted, so both throw rather than hand a screen an empty number.
 */
export function shortSerial(serial: string): string {
    if (!SERIAL_RE.test(serial)) throw new Error(`not a unit serial: ${serial}`);
    const short = serial.replace(/^0+/, '');
    if (!short) throw new Error('an all-zero serial has no short form');
    return short;
}

/**
 * The number as a person reads it: «№ 2808», with a non-breaking space so the
 * sign never ends one line and the digits start the next. Ten zeros and any
 * text that is not a serial — a refused read — are shown as they were read.
 */
export function serialForPeople(serial: string): string {
    if (serial === ALL_ZERO || !SERIAL_RE.test(serial)) return serial;
    return `№\u00a0${shortSerial(serial)}`;
}

export type TypedSerial = { serial: string } | { refusal: string };

/**
 * The ten digits a typed number names, or the server's sentence for why not.
 *
 * Spaces anywhere and one leading «№» are dropped; what is left must be one to
 * ten ASCII digits, left-padded to ten and then checked as a scanned serial is.
 * Never for a scanner burst: a wedge read that lost digits must stay a
 * malformed read, not be padded into another pack's number.
 */
export function readTypedSerial(typed: string): TypedSerial {
    let text = typed.replace(/\s+/g, '');
    if (text.startsWith('№')) text = text.slice(1);
    if (!TYPED_RE.test(text)) return { refusal: NOT_A_SERIAL };
    const serial = text.padStart(SERIAL_DIGITS, '0');
    if (!isWellformedSerial(serial)) return { refusal: badCheckDigit(text) };
    return { serial };
}

/**
 * A search for a pack by its sign, «№ 2808», as the ten digits stored text
 * carries — or null when the query is not one. A bare «2808» needs nothing: it
 * is already inside `0000002808`. The check digit is not judged here; a search
 * that finds nothing says so.
 */
export function serialNeedle(query: string): string | null {
    const match = /^№\s*([0-9]{1,10})$/.exec(query.trim());
    return match?.[1] ? match[1].padStart(SERIAL_DIGITS, '0') : null;
}

/** `pad_serial`: the ten digits, or null when the typed text is not a pack number. */
export function padSerial(typed: string): string | null {
    const read = readTypedSerial(typed);
    return 'serial' in read ? read.serial : null;
}
