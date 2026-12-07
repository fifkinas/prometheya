import type { OpenSection, SourceId } from './sections';

/**
 * Where the office card of «Звернення» stands for one reader («ЗК-4», P-180
 * D8) — the one answer the tab bodies and the menu's «нове» both read.
 *
 * The card mounts in three places (`PanelItemBody`): «Люди › Оплати» for
 * whoever opens it, «Люди › Список» (the foreman's «Штат» is the same tab) for
 * a reader of «Інше» «Оплати» is closed to, and «Система › Стан» for a reader
 * of the bug reports. Each mount's condition lives here once, and the home is
 * the first of them that renders for this reader, in that order. A reader who
 * holds one of the three rights and for whom none renders (a bundle narrowed
 * past all three tabs, a bug reader without «Стан») gets the fallback: the
 * first tab of the first section he opens, where the card stands above that
 * tab's own body. Somebody with none of the three rights has no home, and
 * nothing is asked for him. Pure, so every shape is tested without a screen.
 */

/** The rights the three parts are read by: «Оплата», «Інше», «Помилки». */
export const REQUEST_RIGHTS = [
    'export_salary',
    'answer_staff_requests',
    'answer_bug_reports',
] as const;

/** What a tab body already knows about the viewer (`PanelItemContext`). */
export interface RequestsViewer {
    permissions: readonly string[];
    /** Does this session open an item of the eight-section panel. */
    opens: (id: SourceId) => boolean;
}

/** The tab that holds the card; `fallback` when no mount of its own renders there. */
export interface RequestsHome {
    section: string;
    tab: string;
    fallback: boolean;
}

/** Does the viewer read any part of «Звернення» at all. */
export function readsRequests(permissions: readonly string[]): boolean {
    return REQUEST_RIGHTS.some((right) => permissions.includes(right));
}

/**
 * «Оплати»: the card stands under the rates for every reader of the tab
 * (`PaymentsTab` mounts it with no condition of its own; the tab opens only
 * with `export_salary`).
 */
export const cardOnPayments = (): boolean => true;

/**
 * «Список» / «Штат»: «Інше» is answered by a right that does not open
 * «Оплати», so for such a reader the card stands above the list.
 */
export const cardOnList = (viewer: RequestsViewer): boolean =>
    viewer.permissions.includes('answer_staff_requests') && !viewer.opens('payments');

/** «Стан»: the bug reports, by whoever holds their right. */
export const cardOnState = (viewer: RequestsViewer): boolean =>
    viewer.permissions.includes('answer_bug_reports');

/** The three mounts in the order the home is looked for. */
const MOUNTS: readonly {
    section: string;
    tab: string;
    renders: (viewer: RequestsViewer) => boolean;
}[] = [
    { section: 'people', tab: 'payments', renders: cardOnPayments },
    { section: 'people', tab: 'list', renders: cardOnList },
    { section: 'system', tab: 'state', renders: cardOnState },
];

const tabOpens = (open: readonly OpenSection[], section: string, tab: string): boolean =>
    open.some((entry) => entry.path === section && entry.tabs.some((t) => t.key === tab));

/** The tab that holds the card for this viewer, or null when he has none. */
export function requestsHome(
    viewer: RequestsViewer,
    open: readonly OpenSection[],
): RequestsHome | null {
    if (!readsRequests(viewer.permissions)) return null;
    const mount = MOUNTS.find(
        (entry) => tabOpens(open, entry.section, entry.tab) && entry.renders(viewer),
    );
    if (mount) return { section: mount.section, tab: mount.tab, fallback: false };
    const first = open[0];
    const tab = first?.tabs[0];
    return first && tab ? { section: first.path, tab: tab.key, fallback: true } : null;
}

/** Is this tab where the card stands only as the fallback. */
export function isFallbackHome(home: RequestsHome | null, section: string, tab: string): boolean {
    return Boolean(home?.fallback && home.section === section && home.tab === tab);
}
