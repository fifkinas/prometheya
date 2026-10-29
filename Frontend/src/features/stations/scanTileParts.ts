import { parse } from '@/features/control-panel/sections/batteries/article';

/**
 * How the unit label prints a serial: one unbroken run of ten digits
 * (`Backend/services/label_render.py`, `unit_qr_items` — the compact and the
 * full layout both draw the serial as a single text item, and the tight roll
 * draws none). The screen groups the digits exactly as the label does, so a
 * worker comparing the two reads the same shape; were the label ever to split
 * the number, this list is the one place the screen follows it.
 */
export const LABEL_SERIAL_GROUPS: readonly number[] = [10];

/**
 * The serial cut into the label's groups. Anything that is not a whole label
 * serial — a refused scan of some other code — is returned as it was read, in
 * one piece: there is no label to imitate.
 */
export function serialGroups(serial: string): string[] {
    const total = LABEL_SERIAL_GROUPS.reduce((sum, n) => sum + n, 0);
    if (!/^[0-9]+$/.test(serial) || serial.length !== total) return [serial];
    const groups: string[] = [];
    let at = 0;
    for (const size of LABEL_SERIAL_GROUPS) {
        groups.push(serial.slice(at, at + size));
        at += size;
    }
    return groups;
}

export interface ArticleTitle {
    /** The article without its revision suffix, or the whole name when it is not an article. */
    base: string;
    /** «03» for «…-03»; null when the name follows no article grammar. */
    revision: string | null;
}

/**
 * The article on the scan tile: the name large and the revision small beside
 * it («рев. 03»). The catalogue's own grammar reads the name, so a hand-named
 * card («13S4P Ebike») is drawn whole and gets no revision it does not have.
 */
export function articleTitle(name: string): ArticleTitle {
    const parts = parse(name);
    if (!parts) return { base: name, revision: null };
    const cut = name.lastIndexOf('-');
    return {
        base: cut > 0 ? name.slice(0, cut) : name,
        revision: String(parts.revision).padStart(2, '0'),
    };
}
