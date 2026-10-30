import type { StationView } from '@/api/production.api';

/**
 * The two offers the assembly station opens with («СК-19», 30.10.2026).
 *
 * On 28.10.2026 thirteen packs went out under another article: the station
 * pre-picked the plant-wide «Поточний виріб» and nobody read the name on the
 * screen. Since then nothing is picked when the page loads; the picker offers
 * the article this table made last and the plant's current one, and a tap on
 * either is the pick.
 *
 * The table's own memory in `localStorage` is an OFFER and nothing more: it
 * is read to name the first offer and is never turned into the pick, so a
 * reload asks again, as the owner wanted.
 */

/** An article the station can offer: the card's id, its names and when it was made here. */
export interface ArticleOffer {
    id: number;
    name: string;
    displayName: string | null;
    /** ISO time of the run or the scan the offer comes from. */
    at: string;
}

const KEY_PREFIX = 'station.lastArticle.';

/** The run this page printed last at the table, if the browser kept it. */
export function rememberedArticle(code: string): ArticleOffer | null {
    try {
        const raw = window.localStorage.getItem(KEY_PREFIX + code);
        if (!raw) return null;
        const value: unknown = JSON.parse(raw);
        if (!value || typeof value !== 'object') return null;
        const { id, name, displayName, at } = value as Record<string, unknown>;
        if (typeof id !== 'number' || typeof name !== 'string' || typeof at !== 'string') {
            return null;
        }
        return { id, name, displayName: typeof displayName === 'string' ? displayName : null, at };
    } catch {
        // A private window or a blocked store: the server's fact alone is the offer.
        return null;
    }
}

/** Keep the article just printed at the table, as the next load's first offer. */
export function rememberArticle(code: string, offer: ArticleOffer): void {
    try {
        window.localStorage.setItem(KEY_PREFIX + code, JSON.stringify(offer));
    } catch {
        // Nothing to do: the offer is a convenience, the server still has its own.
    }
}

/**
 * «Останній на цьому столі»: the newer of the server's last «Зібрано» at the
 * table and the run this browser printed there itself.
 */
export function lastAtTable(code: string, view: StationView): ArticleOffer | null {
    const fromServer = view.table_last_battery
        ? {
              id: view.table_last_battery.id,
              name: view.table_last_battery.name,
              displayName: view.table_last_battery.display_name,
              at: view.table_last_battery.at,
          }
        : null;
    const fromPage = rememberedArticle(code);
    if (!fromServer) return fromPage;
    if (!fromPage) return fromServer;
    return Date.parse(fromPage.at) > Date.parse(fromServer.at) ? fromPage : fromServer;
}

/** «сьогодні 14:50», «вчора 14:50», «28.10 14:50» — the station's local day. */
export function offerWhen(iso: string, now: Date = new Date()): string {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    const time = d.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' });
    const day = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1).getTime();
    if (day === today) return `сьогодні ${time}`;
    if (day === yesterday) return `вчора ${time}`;
    return `${d.toLocaleDateString('uk-UA', { day: '2-digit', month: '2-digit' })} ${time}`;
}
