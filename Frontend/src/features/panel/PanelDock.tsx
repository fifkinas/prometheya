import { useRef, useState, type MouseEvent } from 'react';
import { Ellipsis } from 'lucide-react';
import { Link } from 'react-router-dom';

import { Modal } from '@/components/ui';
import type { NavItem } from '@/components/layout/types';

import { useTravellingMark } from './useTravellingMark';

/** A section as the dock and the sheet draw it: the nav entry and its whole address. */
export type DockSection = NavItem & { to: string };

/** How many sections stand in the dock itself; the rest go to «Ще». */
export const DOCK_SLOTS = 4;

/**
 * The sheet's groups, by section id: the floor's day, what the plant makes and
 * keeps, the plant itself. A line is drawn where the group changes, as in the
 * approved picture («Друк» · «Каталог, Якість, Склад» · «Система, Безпека»).
 */
const SHEET_GROUP: Readonly<Record<string, number>> = {
    'sec-overview': 0,
    'sec-shift': 0,
    'sec-people': 0,
    'sec-production': 0,
    'sec-print': 0,
    'sec-catalog': 1,
    'sec-quality': 1,
    'sec-warehouse': 1,
    'sec-system': 2,
    'sec-security': 2,
};

/** The sheet's sections in runs of one group each. */
function inGroups(sections: readonly DockSection[]): DockSection[][] {
    const runs: DockSection[][] = [];
    let last: number | undefined;
    for (const section of sections) {
        const group = SHEET_GROUP[section.id] ?? 0;
        const run = runs[runs.length - 1];
        if (run && group === last) run.push(section);
        else runs.push([section]);
        last = group;
    }
    return runs;
}

const COLUMNS = ['grid-cols-1', 'grid-cols-2', 'grid-cols-3', 'grid-cols-4', 'grid-cols-5'];

/** What a section's entry says to a screen reader: its count or «нове» rides along. */
function entryLabel({ label, badge, dot }: DockSection): string {
    if (badge) return `${label}: ${badge}`;
    return dot ? `${label}: нове` : label;
}

/** The open section ignores a plain click, as in the sidebar («Р-27e»). */
function stayIfOpen(selected: boolean) {
    return (event: MouseEvent<HTMLAnchorElement>) => {
        if (!selected || event.button !== 0) return;
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
    };
}

/** The pill's own mark: a count wins over «нове», as everywhere else. */
function Mark({ badge, dot }: { badge?: number | undefined; dot?: boolean | undefined }) {
    if (badge) {
        return (
            <span
                aria-hidden="true"
                className="tnum absolute -top-1 -right-1 rounded-sm bg-warning/15 px-[5px] text-[11px] leading-4 font-[650] text-warning"
            >
                {badge}
            </span>
        );
    }
    if (!dot) return null;
    return (
        <span
            aria-hidden="true"
            className="absolute top-0.5 right-3 size-2 rounded-full bg-info ring-2 ring-surface"
        />
    );
}

const ENTRY =
    'flex min-h-14 min-w-0 flex-col items-center justify-center gap-[3px] rounded-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent';
const PILL = 'relative grid h-[30px] w-14 place-items-center rounded-full';

interface PanelDockProps {
    /** The sections this session opens, in the registry's order. */
    sections: readonly DockSection[];
    /** The id of the open section, or '' on the door. */
    active: string;
    /** A section is about to be opened («Р-27i»): the shell starts its chunk and its read. */
    onIntent?: ((id: string) => void) | undefined;
}

/**
 * The phone's dock («Р-27d» 3d-5; P-105b fork 5 ★): below 768 px the bottom of
 * the screen is always SECTIONS — the first four this person opens, then «Ще»,
 * which opens a sheet with the rest. A person with four or fewer has no «Ще».
 * The open section's tabs are the strip under its title, never the dock: one
 * place, one meaning.
 *
 * Glass (`glass`, P-103a): the page scrolls under it. Its height is
 * `--panel-dock-h` plus the safe area, the one number the content's bottom
 * room, the shift's save bar (`ForemanDashboard` embedded) and the sheet's
 * floor all read.
 *
 * The sheet goes through `Modal` (`placement="dock"`): Escape, the focus trap
 * and the inert page come with it; it stands on the dock and leaves it in
 * view, «Ще» lit, as the picture draws it.
 */
export default function PanelDock({ sections, active, onIntent }: PanelDockProps) {
    const [sheetOpen, setSheetOpen] = useState(false);
    const crowded = sections.length > DOCK_SLOTS;
    const docked = crowded ? sections.slice(0, DOCK_SLOTS) : sections;
    const rest = crowded ? sections.slice(DOCK_SLOTS) : [];
    const restActive = rest.some((section) => section.id === active);
    // «Р-27i», m3: the open section's pill is one mark that travels along the
    // dock — to «Ще» when the open section lives in the sheet. «Ще» lit by
    // its open sheet alone is a pressed button, not the mark, and keeps its
    // own fill. Until the mark is measured each pill draws its own.
    const dockRef = useRef<HTMLElement>(null);
    const { box, travels } = useTravellingMark(
        dockRef,
        active ? '[data-dock-mark="true"]' : null,
        active,
    );
    const intent = (id: string) =>
        onIntent && {
            onPointerEnter: () => onIntent(id),
            onFocus: () => onIntent(id),
            onTouchStart: () => onIntent(id),
        };
    const restBadge = rest.reduce((sum, section) => sum + (section.badge ?? 0), 0);
    const restDot = rest.some((section) => section.dot);
    if (sections.length === 0) return null;

    const moreOn = sheetOpen || restActive;
    const columns = COLUMNS[docked.length + (crowded ? 1 : 0) - 1] ?? 'grid-cols-5';

    return (
        <>
            <nav
                ref={dockRef}
                aria-label="Розділи"
                data-testid="panel-dock"
                className={`glass fixed inset-x-0 bottom-0 z-30 grid h-[calc(var(--panel-dock-h)+env(safe-area-inset-bottom))] items-start border-t border-glass-edge px-0.5 pt-1.5 pb-[env(safe-area-inset-bottom)] shadow-3 md:hidden ${columns}`}
            >
                {/* Under the pills (each pill is `relative`, so it paints over it). */}
                {box && (
                    <span
                        aria-hidden="true"
                        data-testid="panel-dock-mark"
                        className={`pointer-events-none absolute top-0 left-0 rounded-full bg-accent/[0.18] ${
                            travels ? 'mark-travel' : ''
                        }`}
                        style={{
                            width: box.width,
                            height: box.height,
                            transform: `translate(${box.left}px, ${box.top}px)`,
                        }}
                    />
                )}
                {docked.map((section) => {
                    const { id, to, label, icon: Icon, badge, dot } = section;
                    const selected = id === active;
                    return (
                        <Link
                            key={id}
                            to={to}
                            onClick={stayIfOpen(selected)}
                            {...intent(id)}
                            aria-current={selected ? 'page' : undefined}
                            aria-label={entryLabel(section)}
                            className={`${ENTRY} ${selected ? 'text-ink' : 'text-ink-subtle'}`}
                        >
                            <span
                                data-dock-mark={selected ? 'true' : undefined}
                                className={`${PILL} ${
                                    selected
                                        ? `text-accent-text ${box ? '' : 'bg-accent/[0.18]'}`
                                        : ''
                                }`}
                            >
                                <Icon aria-hidden="true" className="size-[22px]" />
                                <Mark badge={badge} dot={dot} />
                            </span>
                            <span className="max-w-full truncate text-[11px] leading-tight font-semibold">
                                {label}
                            </span>
                        </Link>
                    );
                })}
                {crowded && (
                    <button
                        type="button"
                        aria-haspopup="dialog"
                        aria-expanded={sheetOpen}
                        aria-label={
                            restBadge > 0 ? `Ще: ${restBadge}` : restDot ? 'Ще: нове' : 'Ще'
                        }
                        {...(restActive && !sheetOpen && { 'aria-current': 'page' as const })}
                        onClick={() => setSheetOpen((open) => !open)}
                        className={`${ENTRY} ${moreOn ? 'text-ink' : 'text-ink-subtle'}`}
                    >
                        <span
                            data-dock-mark={restActive ? 'true' : undefined}
                            className={`${PILL} ${moreOn ? 'text-accent-text' : ''} ${
                                (sheetOpen && !restActive) || (restActive && !box)
                                    ? 'bg-accent/[0.18]'
                                    : ''
                            }`}
                        >
                            <Ellipsis aria-hidden="true" className="size-[22px]" />
                            <Mark badge={restBadge} dot={restDot} />
                        </span>
                        <span className="text-[11px] leading-tight font-semibold">Ще</span>
                    </button>
                )}
            </nav>
            {crowded && (
                <Modal
                    isOpen={sheetOpen}
                    onClose={() => setSheetOpen(false)}
                    placement="dock"
                    chrome={false}
                    ariaLabel="Ще"
                    className="glass rounded-t-lg border-t border-glass-edge px-2 pt-1.5 pb-2.5"
                >
                    <span
                        aria-hidden="true"
                        className="mx-auto mt-1 mb-2 block h-1 w-10 rounded-full bg-line-strong"
                    />
                    <nav aria-label="Інші розділи" className="flex flex-col">
                        {inGroups(rest).map((run, index) => (
                            <div
                                key={run[0]?.id ?? index}
                                className={
                                    index > 0
                                        ? 'mt-1 flex flex-col border-t border-glass-edge pt-1'
                                        : 'flex flex-col'
                                }
                            >
                                {run.map((section) => {
                                    const { id, to, label, icon: Icon, badge, dot } = section;
                                    const selected = id === active;
                                    return (
                                        <Link
                                            key={id}
                                            to={to}
                                            onClick={(event) => {
                                                stayIfOpen(selected)(event);
                                                setSheetOpen(false);
                                            }}
                                            {...intent(id)}
                                            aria-current={selected ? 'page' : undefined}
                                            aria-label={entryLabel(section)}
                                            className={`flex min-h-12 items-center gap-3.5 rounded-md px-3 text-base font-semibold text-ink transition-colors duration-100 hover:bg-surface-hover ${
                                                selected ? 'bg-surface-hover' : ''
                                            }`}
                                        >
                                            <Icon
                                                aria-hidden="true"
                                                className={`size-[22px] shrink-0 ${selected ? 'text-accent-text' : 'text-ink-muted'}`}
                                            />
                                            <span className="min-w-0 flex-1">{label}</span>
                                            {badge ? (
                                                <span
                                                    aria-hidden="true"
                                                    className="tnum shrink-0 rounded-sm bg-warning/15 px-[7px] py-px text-xs font-[650] text-warning"
                                                >
                                                    {badge}
                                                </span>
                                            ) : dot ? (
                                                <span
                                                    aria-hidden="true"
                                                    className="shrink-0 rounded-sm bg-info/15 px-[7px] py-px text-xs font-semibold text-info"
                                                >
                                                    нове
                                                </span>
                                            ) : null}
                                        </Link>
                                    );
                                })}
                            </div>
                        ))}
                    </nav>
                </Modal>
            )}
        </>
    );
}
