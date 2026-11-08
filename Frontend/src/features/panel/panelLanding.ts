import {
    PANEL_ITEMS,
    itemPath,
    type PanelItem,
    type PanelItemId,
    type PanelSection,
} from './sections';

/**
 * Where «Панель» opens, and what an address inside it means («Р-27», pass 3).
 *
 * The URL is the state: `/panel/<section>/<item>` names what is on screen, and
 * nothing else remembers it (the control panel's `director_active_tab` is
 * gone). Pure, so each rule is tested without a router.
 */

/**
 * The section a session lands on at `/panel`.
 *
 * A finger for a pointer is the foreman's tablet on the wall: «Зміна» when it
 * opens. A mouse is an office: «Огляд» when it opens. Otherwise the first
 * section that opens; null when none does — the door says so in words.
 */
export function landingSection(
    open: readonly PanelSection[],
    coarse: boolean,
): PanelSection | null {
    const preferred = coarse ? 'shift' : 'overview';
    return open.find((section) => section.path === preferred) ?? open[0] ?? null;
}

export type PanelPlace =
    | { kind: 'door' }
    | { kind: 'redirect'; to: string }
    | { kind: 'item'; section: PanelSection; item: PanelItem }
    | { kind: 'person'; section: PanelSection; workerId: number };

/**
 * Read `/panel/<section>/<item>` against what this session opens.
 *
 * - nothing open → the door;
 * - `/panel` → the landing section's first item;
 * - `/panel/<section>` → that section's first open item;
 * - an unknown section, or an item this session does not open → the landing;
 * - `/panel/people/<number>` → a person, when the panel was handed a page for
 *   one (`persons`), the landing otherwise.
 *
 * Every redirect names the whole address, so the address always says which
 * item is drawn.
 */
export function resolvePanelPlace(
    open: readonly PanelSection[],
    segments: readonly string[],
    coarse: boolean,
    persons = false,
): PanelPlace {
    const landing = landingSection(open, coarse);
    const first = landing?.items[0];
    if (!landing || !first) return { kind: 'door' };
    const home = `/panel/${landing.path}/${first.id}`;

    const [sectionPath, itemId, ...rest] = segments.filter(Boolean);
    if (!sectionPath) return { kind: 'redirect', to: home };

    const section = open.find((entry) => entry.path === sectionPath);
    if (!section) return { kind: 'redirect', to: home };
    if (!itemId) {
        const opening = section.items[0];
        return { kind: 'redirect', to: opening ? `/panel/${section.path}/${opening.id}` : home };
    }

    if (persons && section.path === 'people' && /^\d+$/.test(itemId) && rest.length === 0) {
        const workerId = Number(itemId);
        if (Number.isSafeInteger(workerId) && workerId > 0) {
            return { kind: 'person', section, workerId };
        }
    }

    const item = section.items.find((entry) => entry.id === itemId);
    if (!item || rest.length > 0) return { kind: 'redirect', to: home };
    return { kind: 'item', section, item };
}

/**
 * Where an old control-panel address leads in «Панель» («Р-27», pass 3).
 *
 * `/control-panel/<item>` keeps its item when the item still exists;
 * `?worker=<id>` (the board's «Відкрити картку», «И-6») is a person in
 * «Люди»; `?mode=scheme` («Я-2», «Схема залу») is «Розподіл». The query string
 * travels along, so the panel still opens that person or that mode. Anything
 * else is the panel's own landing.
 */
export function controlPanelTarget(rest: string, search: string): string {
    const query = new URLSearchParams(search);
    const asked = rest.split('/')[0] ?? '';
    let item: PanelItemId | null = PANEL_ITEMS.some((entry) => entry.id === asked)
        ? (asked as PanelItemId)
        : null;
    if (item === null && query.has('worker')) item = 'people';
    if (item === null && query.get('mode') === 'scheme') item = 'personnel';
    return `${item ? itemPath(item) : '/panel'}${search}`;
}
