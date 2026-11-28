import { LogOut, UserRound } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';

import { ThemeToggleButton } from '@/components/ui';
import { panelLinksFor } from './panelLinks';
import type { NavItem } from './types';

interface SidebarProps {
    nav: readonly NavItem[];
    active: string;
    onSelect: (id: string) => void;
    userName: string;
    roleLabel: string;
    onLogout: () => void;
    /** Open «Мій профіль». Absent — the control is not drawn at all. */
    onOpenProfile?: () => void;
    permissions: string[];
    /** An outside partner («У-1»): no «Кабінет працівника» link. */
    isExternal?: boolean;
}

/**
 * ≥1024: 240px rail with labels. 768–1023: 64px icon rail (labels hidden,
 * title attr carries them). <768: not rendered — TopBar carries the nav and
 * this rail's footer instead. The permission filter hides sections the
 * session may not open; the server still enforces on every request.
 *
 * The rail is its own scroll container, pinned to the viewport: `md:sticky
 * md:top-0 md:h-screen` with the section list taking the overflow. Before
 * that it was as tall as the page, so on any long screen the footer — the
 * foreman panel, the name, the theme, «Вийти» — sat below the fold and the
 * owner had to scroll the whole warehouse table to reach «Вийти»
 * (21.08.2026: «сделай его закрепленным в левом нижнем углу»).
 *
 * These classes alone did not do it. `#root` carried `overflow-y: scroll` for
 * the scrollbar gutter, which made it a scroll container that never scrolls,
 * and a `sticky` child of a box that never scrolls sticks to nothing. The rule
 * lives on `<html>` now; `src/test/scroll-container.test.ts` fails if it comes
 * back, because nothing here would.
 */
export default function Sidebar({
    nav,
    active,
    onSelect,
    userName,
    roleLabel,
    onLogout,
    onOpenProfile,
    permissions,
    isExternal = false,
}: SidebarProps) {
    const navigate = useNavigate();
    const { pathname } = useLocation();
    const visible = nav.filter((item) => !item.permission || permissions.includes(item.permission));
    const panelLinks = panelLinksFor(permissions, pathname, isExternal);

    return (
        <aside className="hidden md:sticky md:top-0 md:flex md:h-screen md:self-start md:w-16 lg:w-60 shrink-0 flex-col border-r border-line bg-surface">
            <div className="px-3 py-5 lg:px-5">
                <span
                    lang="en"
                    className="hidden lg:block text-base font-semibold tracking-tight text-ink"
                >
                    Promethea
                </span>
                <span
                    className="lg:hidden block text-center text-base font-semibold text-accent-text"
                    aria-hidden="true"
                >
                    П
                </span>
            </div>

            <nav
                aria-label="Розділи панелі"
                className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto px-2 lg:px-3"
            >
                {visible.map(({ id, label, icon: Icon, badge, dot }) => {
                    const fresh = !badge && Boolean(dot);
                    const selected = id === active;
                    return (
                        <button
                            key={id}
                            title={label}
                            // Between 768 and 1023 the label span is hidden and
                            // the icon is aria-hidden, so `title` was the only
                            // name left — and a touch device never surfaces a
                            // title. On the wide rail it repeats the visible
                            // text, which is exactly what an accessible name is.
                            aria-label={
                                badge ? `${label}: ${badge}` : fresh ? `${label}: нове` : label
                            }
                            aria-current={selected ? 'page' : undefined}
                            onClick={() => onSelect(id)}
                            className={`flex min-h-11 items-center gap-3 rounded-md px-3 py-2.5 text-sm font-semibold transition-colors duration-100 ${
                                selected
                                    ? 'bg-accent/10 text-accent-text'
                                    : 'text-ink-muted hover:bg-surface-hover hover:text-ink'
                            }`}
                        >
                            <Icon size={20} aria-hidden="true" className="shrink-0" />
                            <span className="hidden lg:inline">{label}</span>
                            {/* On the narrow rail the label is hidden and only
                                the icon is left, so the count rides beside the
                                icon rather than vanishing with the text. */}
                            {Boolean(badge) && (
                                <span
                                    aria-hidden="true"
                                    className="ml-auto rounded-full bg-warning/15 px-2 py-0.5 text-xs font-semibold text-warning"
                                >
                                    {badge}
                                </span>
                            )}
                            {/* «Ю»: the word on the wide rail, a dot of the same
                                tone on the narrow one, where there is no room. */}
                            {fresh && (
                                <>
                                    <span
                                        aria-hidden="true"
                                        className="ml-auto hidden rounded-full bg-info/15 px-2 py-0.5 text-xs font-semibold text-info lg:inline"
                                    >
                                        нове
                                    </span>
                                    <span
                                        aria-hidden="true"
                                        className="ml-auto size-2 shrink-0 rounded-full bg-info lg:hidden"
                                    />
                                </>
                            )}
                        </button>
                    );
                })}
            </nav>

            <div className="mt-auto flex shrink-0 flex-col gap-1 border-t border-line p-2 lg:p-3">
                {/* Every other screen the session may open, permission-filtered
                    the way the sections above are: a control drawn without its
                    right teases a 403 (owner, 19.08.2026, about the foreman
                    button HR could see). The list comes from panelLinks so the
                    control panel, HR and the warehouse offer the same doors. */}
                {panelLinks.map(({ to, label, icon: LinkIcon }) => (
                    <button
                        key={to}
                        title={label}
                        aria-label={label}
                        onClick={() => navigate(to)}
                        className="flex min-h-11 items-center gap-3 rounded-md px-3 py-2.5 text-sm font-semibold text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-ink"
                    >
                        <LinkIcon size={20} aria-hidden="true" className="shrink-0" />
                        <span className="hidden lg:inline">{label}</span>
                    </button>
                ))}
                <div className="hidden lg:flex items-center justify-between gap-2 px-3 py-2">
                    <div className="min-w-0">
                        <div className="truncate text-sm font-semibold text-ink">{userName}</div>
                        <div className="overline">{roleLabel}</div>
                    </div>
                    <ThemeToggleButton />
                </div>
                {/* The wall tablets sit at 768–1023, where the block above is
                    hidden — so on the one device that lives under changing
                    shop-floor light there was no way to switch theme at all. */}
                <div className="flex justify-center py-1 lg:hidden">
                    <ThemeToggleButton />
                </div>
                {/* Directly above «Вийти», because the two questions arrive
                    together: «а звідки я ще залогінений?» is asked by the
                    person who was about to sign out and thought better of it.
                    No permission gate — this is the caller's own account, and
                    a worker with no rights at all must still be able to see
                    that their number was used from a phone they do not own. */}
                {onOpenProfile && (
                    <button
                        title="Мій профіль"
                        aria-label="Мій профіль"
                        onClick={onOpenProfile}
                        className="flex min-h-11 items-center gap-3 rounded-md px-3 py-2.5 text-sm font-semibold text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-ink"
                    >
                        <UserRound size={20} aria-hidden="true" className="shrink-0" />
                        <span className="hidden lg:inline">Мій профіль</span>
                    </button>
                )}
                <button
                    title="Вийти"
                    aria-label="Вийти"
                    onClick={onLogout}
                    className="flex min-h-11 items-center gap-3 rounded-md px-3 py-2.5 text-sm font-semibold text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-danger"
                >
                    <LogOut size={20} aria-hidden="true" className="shrink-0" />
                    <span className="hidden lg:inline">Вийти</span>
                </button>
            </div>
        </aside>
    );
}
