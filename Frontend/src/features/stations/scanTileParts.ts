import { parse } from '@/features/control-panel/sections/batteries/article';
import { serialForPeople } from '@/lib/serial';

/**
 * The serial on the scan tile, as the unit label prints it beside its symbol
 * (`Backend/services/label_render.py`, `unit_serial_line`): since «З-12» the
 * short form in one piece, «№ 2808» for `0000002808`, so a worker comparing
 * the screen with the label in hand reads the same figure. Anything that is
 * not a whole label serial — a refused read of some other code — is returned
 * as it was read: there is no label to imitate. One element, so a label that
 * ever splits the number again changes this list and nothing else.
 */
export function serialGroups(serial: string): string[] {
    return [serialForPeople(serial)];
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
