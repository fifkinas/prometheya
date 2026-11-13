import {
    LEGACY_ADDRESSES,
    SOURCE_HOME,
    sourcePath,
    tabPath,
    type OpenSection,
    type OpenTab,
    type SourceId,
} from './sections';

/**
 * Where «Панель» opens, and what an address inside it means («Р-27», pass 3;
 * ten sections since «Р-27d» 3d-3).
 *
 * The URL is the state: `/panel/<section>/<tab>` names what is on screen, and
 * nothing else remembers it. Pure, so each rule is tested without a router.
 */

/**
 * The section a session lands on at `/panel`.
 *
 * A finger for a pointer is the foreman's tablet on the wall: «Зміна» when it
 * opens. A mouse is an office: «Огляд» when it opens. Otherwise the first
 * section that opens; null when none does — the door says so in words.
 */
export function landingSection(open: readonly OpenSection[], coarse: boolean): OpenSection | null {
    const preferred = coarse ? 'shift' : 'overview';
    return open.find((section) => section.path === preferred) ?? open[0] ?? null;
}

export type PanelPlace =
    | { kind: 'door' }
    | { kind: 'redirect'; to: string }
    | { kind: 'tab'; section: OpenSection; tab: OpenTab }
    | { kind: 'person'; section: OpenSection; workerId: number };

/**
 * Read `/panel/<section>/<tab>` against what this session opens.
 *
 * - nothing open → the door;
 * - `/panel` → the landing section's first tab;
 * - `/panel/<section>` → that section's first open tab;
 * - an address of the eight-section panel (`/panel/overview/audit`) → where
 *   that item lives now, for one release («Р-27c» deletes them);
 * - an unknown section, or a tab this session does not open → the landing;
 * - `/panel/people/<number>` → a person, when the panel was handed a page for
 *   one (`persons`), the landing otherwise.
 *
 * Every redirect names the whole address, so the address always says which
 * tab is drawn.
 */
export function resolvePanelPlace(
    open: readonly OpenSection[],
    segments: readonly string[],
    coarse: boolean,
    persons = false,
): PanelPlace {
    const landing = landingSection(open, coarse);
    const first = landing?.tabs[0];
    if (!landing || !first) return { kind: 'door' };
    const home = tabPath(landing.path, first.key);

    const [sectionPath, tabKey, ...rest] = segments.filter(Boolean);
    if (!sectionPath) return { kind: 'redirect', to: home };

    const section = open.find((entry) => entry.path === sectionPath);
    if (section && !tabKey) {
        const opening = section.tabs[0];
        return { kind: 'redirect', to: opening ? tabPath(section.path, opening.key) : home };
    }

    if (
        section &&
        persons &&
        section.path === 'people' &&
        tabKey &&
        /^\d+$/.test(tabKey) &&
        rest.length === 0
    ) {
        const workerId = Number(tabKey);
        if (Number.isSafeInteger(workerId) && workerId > 0) {
            return { kind: 'person', section, workerId };
        }
    }

    const tab = section?.tabs.find((entry) => entry.key === tabKey);
    if (section && tab && rest.length === 0) return { kind: 'tab', section, tab };

    // The eight-section panel's addresses, before the landing: a bookmark of
    // «Огляд › Журнал» opens «Безпека › Журнал».
    const legacy = LEGACY_ADDRESSES[`${sectionPath}/${tabKey ?? ''}`];
    if (legacy && rest.length === 0) {
        const [s, t] = SOURCE_HOME[legacy];
        const there = open.find((entry) => entry.path === s)?.tabs.some((x) => x.key === t);
        return { kind: 'redirect', to: there ? tabPath(s, t) : home };
    }
    return { kind: 'redirect', to: home };
}

/**
 * Where an old control-panel address leads in «Панель» («Р-27», pass 3).
 *
 * `/control-panel/<item>` leads to where that item lives now;
 * `?worker=<id>` (the board's «Відкрити картку», «И-6») is a person in
 * «Люди»; `?mode=scheme` («Я-2», «Схема залу») is «Розподіл». The query string
 * travels along, so the panel still opens that person or that mode. Anything
 * else is the panel's own landing.
 */
export function controlPanelTarget(rest: string, search: string): string {
    const query = new URLSearchParams(search);
    const asked = rest.split('/')[0] ?? '';
    let item: SourceId | null = Object.hasOwn(SOURCE_HOME, asked) ? (asked as SourceId) : null;
    if (item === null && query.has('worker')) item = 'people';
    if (item === null && query.get('mode') === 'scheme') item = 'personnel';
    return `${item ? sourcePath(item) : '/panel'}${search}`;
}
