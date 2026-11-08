import { Link } from 'react-router-dom';

import type { NavItem } from '@/components/layout/types';

interface PanelNavProps {
    /** The open sections, as nav entries: id, label, icon, count, «нове». */
    sections: readonly (NavItem & { path: string })[];
    active: string;
}

/**
 * The sections of «Панель» from 768 px up (S8).
 *
 * Two densities of one list, switched by CSS and never drawn twice:
 *
 * - the sidebar (S8-director): 224 px, the icon beside the word, 40 px rows —
 *   a desktop with a mouse from 1024 px;
 * - the rail (S8-foreman): 96 px, the icon over the word, 68 px targets — the
 *   `rail` variant in `index.css`: a finger for a pointer up to 1280 px (the
 *   wall tablet), and any screen from 768 to 1023 px.
 *
 * Each entry is a link: the address is the panel's state, so a section can be
 * opened in a new tab and the browser's «назад» goes back a section.
 *
 * Pinned to the viewport (`sticky top-0 h-dvh`), its own scroll box: a long
 * section never pushes the list off the screen.
 */
export default function PanelNav({ sections, active }: PanelNavProps) {
    return (
        <aside
            data-testid="panel-nav"
            className="hidden w-56 shrink-0 flex-col gap-3.5 border-r border-line bg-canvas px-3 pt-4 pb-3 md:sticky md:top-0 md:flex md:h-dvh md:self-start rail:w-24 rail:px-2 rail:pt-3.5"
        >
            <div className="px-2.5 pt-0.5 pb-1 rail:px-0 rail:text-center">
                <span className="text-lg font-bold tracking-tight text-ink rail:hidden">
                    Прометея
                </span>
                <span
                    className="hidden text-xl font-bold text-accent-text rail:inline"
                    aria-hidden="true"
                >
                    П
                </span>
            </div>
            <nav
                aria-label="Розділи панелі"
                className="flex min-h-0 flex-col gap-0.5 overflow-y-auto rail:gap-1.5"
            >
                {sections.map(({ id, path, label, icon: Icon, badge, dot }) => {
                    const selected = id === active;
                    const fresh = !badge && Boolean(dot);
                    return (
                        <Link
                            key={id}
                            to={`/panel/${path}`}
                            aria-current={selected ? 'page' : undefined}
                            aria-label={
                                badge ? `${label}: ${badge}` : fresh ? `${label}: нове` : label
                            }
                            className={`relative flex min-h-10 items-center gap-3 rounded-md px-3 text-[14.5px] font-[550] transition-colors duration-100 rail:min-h-[68px] rail:flex-col rail:justify-center rail:gap-[5px] rail:px-1 rail:py-1.5 rail:text-center rail:text-[13px] rail:font-semibold ${
                                selected
                                    ? 'bg-surface-hover text-ink'
                                    : 'text-ink-muted hover:bg-surface-hover hover:text-ink'
                            }`}
                        >
                            <Icon
                                aria-hidden="true"
                                className={`size-5 shrink-0 rail:size-6 ${selected ? 'text-accent-text' : ''}`}
                            />
                            <span className="min-w-0 rail:w-full rail:break-words">{label}</span>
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
        </aside>
    );
}
