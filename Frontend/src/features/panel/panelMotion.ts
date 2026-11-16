import { PANEL_SECTIONS } from './sections';

/**
 * Where a new screen of «Панель» enters from («Р-27i», m1 variant «А», the
 * owner's pick of 16.11.2026): the side of what was pressed.
 *
 * - `right` / `left`: a tab of the same section, to the right or the left of
 *   the one that was open — the tab row is read left to right.
 * - `down` / `up`: another section, lower or higher in the rail (and in the
 *   dock, which keeps the rail's order).
 */
export type EntryDirection = 'right' | 'left' | 'down' | 'up';

/** The class of `index.css` that plays each entry. */
export const ENTRY_CLASS: Readonly<Record<EntryDirection, string>> = {
    right: 'panel-enter-right',
    left: 'panel-enter-left',
    down: 'panel-enter-down',
    up: 'panel-enter-up',
};

/** `/panel/<section>/<tab>` → the indices of both in the registry, or null. */
function indicesOf(path: string): [number, number] | null {
    const [, panel, section, tab] = path.split('/');
    if (panel !== 'panel' || !section || !tab) return null;
    const s = PANEL_SECTIONS.findIndex((entry) => entry.path === section);
    const t =
        s === -1 ? -1 : (PANEL_SECTIONS[s]?.tabs.findIndex((entry) => entry.key === tab) ?? -1);
    return s === -1 || t === -1 ? null : [s, t];
}

/**
 * The direction of the entry from the tab that was open to the tab now open,
 * by the registry's order (`sections.ts`): the previous index against the
 * next. Null when there is nothing to compare — the first paint, the door, a
 * person's page, the same tab again — and then nothing is played.
 *
 * The registry's order and not this session's: rights only hide (R6), so the
 * order of what one person sees is the registry's order with gaps.
 */
export function entryDirection(from: string | null, to: string | null): EntryDirection | null {
    if (from === null || to === null || from === to) return null;
    const prev = indicesOf(from);
    const next = indicesOf(to);
    if (!prev || !next) return null;
    const [prevSection, prevTab] = prev;
    const [nextSection, nextTab] = next;
    if (prevSection !== nextSection) return nextSection > prevSection ? 'down' : 'up';
    if (prevTab === nextTab) return null;
    return nextTab > prevTab ? 'right' : 'left';
}
