import { useRef, type ReactNode } from 'react';
import { Search } from 'lucide-react';
import { Link } from 'react-router-dom';

import type { NavItem } from '@/components/layout/types';

import PanelMark from './PanelMark';
import { useTravellingMark } from './useTravellingMark';

interface PanelNavProps {
    /**
     * The open sections, as nav entries: id, label, icon, count, «нове», and
     * `to` — the whole address of the section's first open item.
     */
    sections: readonly (NavItem & { to: string })[];
    active: string;
    /** Open the search (Ctrl+K). Absent — no row is drawn. */
    onSearch?: (() => void) | undefined;
    /**
     * At the foot of the sidebar and of the rail: how fresh the data is. The
     * rail drew none until «Р-27d» 3d-5, so a wall tablet never said its link
     * was down.
     */
    footer?: ReactNode;
    /**
     * A section is about to be opened — the pointer is over it, it has focus,
     * a finger touched it («Р-27i»): the shell starts its chunk and its read.
     */
    onIntent?: ((id: string) => void) | undefined;
}

/**
 * The sections of «Панель» from 768 px up (S8).
 *
 * Two densities of one list, switched by CSS and never drawn twice:
 *
 * - the sidebar (S8-director): 224 px, the icon beside the word, 40 px rows —
 *   a desktop with a mouse from 1024 px;
 * - the rail (S8-foreman): 100 px, the icon over the word, 68 px targets — the
 *   `rail` variant in `index.css`: a finger for a pointer up to 1280 px (the
 *   wall tablet), and any screen from 768 to 1023 px. A label never breaks
 *   inside a word (night smoke, 14.11.2026: «Виробницт / во»): measured in
 *   Plex Sans 600, «Виробництво» is 83 px at 13 px, 79 px even at −0.03em,
 *   and 73.7 px at 12 px with `tracking-tight` — so the label is one step
 *   smaller (`text-xs`), tight, and the rail 4 px wider (96 → 100), which
 *   gives a label 75 px (100 − 2 × 8 padding − 1 border − 2 × 4 padding).
 *
 * Each entry is a link: the address is the panel's state, so a section can be
 * opened in a new tab and the browser's «назад» goes back a section.
 *
 * Each link names the item it opens, `/panel/<section>/<item>`, never the bare
 * `/panel/<section>` («Р-27e»): that address is one the panel only redirects,
 * and the redirect once tore the whole shell down for a commit — the black
 * flash the owner saw on every click. The section already open ignores a plain
 * click: no navigation, no history entry, nothing drawn again. A click with a
 * modifier (a new tab, a new window) is the browser's and passes through.
 *
 * Pinned to the viewport (`sticky top-0 h-dvh`), its own scroll box: a long
 * section never pushes the list off the screen.
 */
export default function PanelNav({ sections, active, onSearch, footer, onIntent }: PanelNavProps) {
    // «Р-27i», m3: the open section's highlight is one mark that travels down
    // or up the list, instead of one row's background going out and
    // another's coming on. Until it is measured the open row draws its own.
    const listRef = useRef<HTMLElement>(null);
    const { box, travels } = useTravellingMark(
        listRef,
        active ? '[aria-current="page"]' : null,
        active,
    );
    return (
        <aside
            data-testid="panel-nav"
            className="hidden w-56 shrink-0 flex-col gap-3.5 border-r border-line bg-canvas px-3 pt-4 pb-3 md:sticky md:top-0 md:flex md:h-dvh md:self-start rail:w-[100px] rail:px-2 rail:pt-3.5"
        >
            {/* The company's flame beside its name, written in Latin as its logo
                writes it (owner, 28.11.2026); the rail keeps the flame. */}
            <div className="flex items-center gap-2 px-2.5 pt-0.5 pb-1 rail:justify-center rail:px-0">
                <PanelMark className="h-7 w-auto shrink-0 rail:h-[30px]" />
                <span
                    lang="en"
                    className="text-lg font-bold tracking-tight text-ink rail:hidden"
                >
                    Promethea
                </span>
            </div>
            {/* The search sat in the old panel's top bar; the bar of S8 has
                no room for it, so it heads the list it searches. */}
            {onSearch && (
                <button
                    type="button"
                    onClick={onSearch}
                    aria-keyshortcuts="Control+K"
                    className="flex min-h-10 items-center gap-3 rounded-md border border-line px-3 text-[14.5px] font-[550] text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-ink rail:min-h-[68px] rail:flex-col rail:justify-center rail:gap-[5px] rail:border-0 rail:px-1 rail:text-xs rail:font-semibold rail:tracking-tight"
                >
                    <Search aria-hidden="true" className="size-5 shrink-0 rail:size-6" />
                    <span>Пошук</span>
                    <kbd className="ml-auto rounded border border-line px-1.5 font-sans text-xs font-semibold text-ink-subtle rail:hidden">
                        Ctrl+K
                    </kbd>
                </button>
            )}
            <nav
                ref={listRef}
                aria-label="Розділи панелі"
                className="relative flex min-h-0 flex-col gap-0.5 overflow-y-auto rail:gap-1.5"
            >
                {/* Behind the rows (each row is `relative`, so it paints over
                    it), inside the scroller, so it scrolls with them. */}
                {box && (
                    <span
                        aria-hidden="true"
                        data-testid="panel-nav-mark"
                        className={`pointer-events-none absolute top-0 left-0 rounded-md bg-surface-hover ${
                            travels ? 'mark-travel' : ''
                        }`}
                        style={{
                            width: box.width,
                            height: box.height,
                            transform: `translate(${box.left}px, ${box.top}px)`,
                        }}
                    />
                )}
                {sections.map(({ id, to, label, icon: Icon, badge, dot }) => {
                    const selected = id === active;
                    const fresh = !badge && Boolean(dot);
                    return (
                        <Link
                            key={id}
                            to={to}
                            onClick={(event) => {
                                if (!selected || event.button !== 0) return;
                                if (
                                    event.metaKey ||
                                    event.ctrlKey ||
                                    event.shiftKey ||
                                    event.altKey
                                ) {
                                    return;
                                }
                                event.preventDefault();
                            }}
                            aria-current={selected ? 'page' : undefined}
                            {...(onIntent && {
                                onPointerEnter: () => onIntent(id),
                                onFocus: () => onIntent(id),
                                onTouchStart: () => onIntent(id),
                            })}
                            aria-label={
                                badge ? `${label}: ${badge}` : fresh ? `${label}: нове` : label
                            }
                            className={`relative flex min-h-10 items-center gap-3 rounded-md px-3 text-[14.5px] font-[550] transition-colors duration-100 rail:min-h-[68px] rail:flex-col rail:justify-center rail:gap-[5px] rail:px-1 rail:py-1.5 rail:text-center rail:text-xs rail:font-semibold rail:tracking-tight ${
                                selected
                                    ? `text-ink ${box ? '' : 'bg-surface-hover'}`
                                    : 'text-ink-muted hover:bg-surface-hover hover:text-ink'
                            }`}
                        >
                            <Icon
                                aria-hidden="true"
                                className={`size-5 shrink-0 rail:size-6 ${selected ? 'text-accent-text' : ''}`}
                            />
                            <span className="min-w-0 rail:w-full rail:break-normal">{label}</span>
                            {Boolean(badge) && (
                                <span
                                    aria-hidden="true"
                                    className="tnum ml-auto rounded-sm bg-warning/15 px-[7px] py-px text-xs font-[650] text-warning rail:absolute rail:top-1.5 rail:right-2 rail:ml-0"
                                >
                                    {badge}
                                </span>
                            )}
                            {fresh && (
                                <>
                                    <span
                                        aria-hidden="true"
                                        className="ml-auto rounded-sm bg-info/15 px-[7px] py-px text-xs font-semibold text-info rail:hidden"
                                    >
                                        нове
                                    </span>
                                    <span
                                        aria-hidden="true"
                                        className="absolute top-2 right-3 hidden size-2 rounded-full bg-info rail:block"
                                    />
                                </>
                            )}
                        </Link>
                    );
                })}
            </nav>
            {footer && (
                <div data-testid="panel-nav-footer" className="mt-auto px-2.5 rail:px-0">
                    {footer}
                </div>
            )}
        </aside>
    );
}
