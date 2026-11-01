/**
 * What a QR read by the cabinet's camera, or typed into its code field, says
 * about a table («П-10», 26.09.2026).
 *
 * The page never follows a scanned link. A QR in the wild may carry anything,
 * and the one thing this screen wants from a sticker is its code, so the text
 * is read and never opened: `/w/<code>` on any host (the sticker's host is
 * `PUBLIC_BASE_URL` and may change), or a bare code. Everything else is refused
 * with the sentence that names what was actually scanned, because the two
 * other QR codes a worker meets every day are right next to the table.
 *
 * Since «СК-23» the code on a station's screen is the table's too: its link
 * carries `?session=<id>`, and only the id is taken out — the page opens its
 * own `/?session=<id>`, never the scanned address.
 */

/** The server's rule for a table code (`_WORKPLACE_CODE_RE`, `production_service.py`). */
export const TABLE_CODE_RE = /^[0-9a-z_]{1,16}$/;

/** A unit label carries its bare ten-digit serial (`SERIAL_RE`, `core/serials.py`). */
const SERIAL_RE = /^[0-9]{10}$/;
/** What a person may type for a pack: its short form, one to ten digits («З-12»). */
const TYPED_SERIAL_RE = /^[0-9]{1,10}$/;

export const SCANNED_A_UNIT = 'Це етикетка виробу, а не стола. Наведіть камеру на наклейку стола.';
/** For «Знайти виріб»: the table screen's code is not a pack. */
export const SCANNED_A_LOGIN = 'Це код з екрана стола, а не етикетка виробу.';
export const SCANNED_NOTHING = 'Це не наклейка стола.';
/** The server's own sentence for a malformed code (`WORKPLACE_CODE_RULE`). */
export const CODE_RULE = 'Код столу — латиниця, цифри й підкреслення, до 16 символів';

export type ScannedTable = { code: string } | { session: string } | { refusal: string };

/** The shape of a code a station mints (`secrets.token_urlsafe(12)` and the like). */
const SESSION_ID_RE = /^[A-Za-z0-9_-]{8,64}$/;

/** The code out of a sticker link, or null when the path is not a table's. */
function codeFromUrl(url: URL): string | null {
    const match = /^\/w\/([^/]+)\/?$/.exec(url.pathname);
    if (!match?.[1]) return null;
    let code: string;
    try {
        code = decodeURIComponent(match[1]);
    } catch {
        return null;
    }
    code = code.trim().toLowerCase();
    return TABLE_CODE_RE.test(code) ? code : null;
}

function asUrl(text: string): URL | null {
    if (!/^https?:\/\//i.test(text)) return null;
    try {
        return new URL(text);
    } catch {
        return null;
    }
}

/**
 * A table code, or the sentence that says why this is not one.
 *
 * `typed` is the code field's case: a person typing «S4_8» means `s4_8`, and a
 * pasted sticker link is as good as a scanned one. What differs is the answer
 * to garbage — a typed «abc-1» is a code with a wrong character, not «this is
 * not a sticker».
 */
export function readTableCode(raw: string, typed = false): ScannedTable {
    const text = raw.trim();
    if (!text) return { refusal: typed ? CODE_RULE : SCANNED_NOTHING };

    const url = asUrl(text);
    if (url) {
        const code = codeFromUrl(url);
        if (code) return { code };
        const session = url.searchParams.get('session');
        if (session !== null) {
            return SESSION_ID_RE.test(session) ? { session } : { refusal: SCANNED_NOTHING };
        }
        return { refusal: SCANNED_NOTHING };
    }

    // Before the code rule: ten digits are a legal table code by the letter of
    // it, and a person pointing the camera at a pack means the pack.
    if (SERIAL_RE.test(text)) return { refusal: SCANNED_A_UNIT };

    const code = text.toLowerCase();
    if (TABLE_CODE_RE.test(code)) return { code };
    return { refusal: typed ? CODE_RULE : SCANNED_NOTHING };
}

export const SCANNED_A_TABLE = 'Це наклейка стола, а не етикетка виробу.';
export const SERIAL_RULE = 'Серійний номер — це десять цифр з етикетки виробу.';

export type ScannedSerial = { serial: string } | { refusal: string };

/**
 * A pack's serial, or the sentence that says why this is not one
 * («Знайти виріб», «П-2»).
 *
 * The twin of `readTableCode` for the other label: a unit QR carries the bare
 * ten digits, and a person looking for a pack may just as well point the
 * camera at the table sticker beside it — that is named, not called garbage.
 * Spaces a person types between digit groups are dropped.
 *
 * Since «З-12» a person types the short form the label prints — «2808» or
 * «№ 2808» — and it is left-padded to the ten digits the row carries. The
 * check digit is the server's to judge (`pad_serial`): its refusal names the
 * number, and a second wording here would drift from it.
 */
export function readSerial(raw: string): ScannedSerial {
    const text = raw.trim();
    const url = asUrl(text);
    if (url) {
        if (codeFromUrl(url)) return { refusal: SCANNED_A_TABLE };
        if (url.searchParams.has('session')) return { refusal: SCANNED_A_LOGIN };
        return { refusal: SERIAL_RULE };
    }
    let digits = text.replace(/\s+/g, '');
    if (digits.startsWith('№')) digits = digits.slice(1);
    if (TYPED_SERIAL_RE.test(digits)) return { serial: digits.padStart(10, '0') };
    return { refusal: SERIAL_RULE };
}
