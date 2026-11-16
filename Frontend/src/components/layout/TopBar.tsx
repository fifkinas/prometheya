import { useEffect, useRef, useState, type ReactNode } from 'react';
import { LogOut, Menu, UserRound } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';

import { Tabs, ThemeToggleButton } from '@/components/ui';
import { usePrefersReducedMotion } from '@/hooks/usePrefersReducedMotion';
import { panelLinksFor } from './panelLinks';
import type { NavItem } from './types';

interface TopBarProps {
    title: string;
    actions?: ReactNode;
    /** Phone fallback nav (<768): rendered as a scrollable tab strip. */
    nav?: readonly NavItem[];
    active?: string;
    onSelect?: (id: string) => void;
    permissions?: string[];
    /** An outside partner («У-1»): no «Кабінет працівника» link. */
    isExternal?: boolean;
    /** Below 768 the sidebar is gone, so its footer is rebuilt here. */
    userName?: string;
    roleLabel?: string;
    onLogout?: () => void;
    /** Open «Мій профіль». Absent — the control is not drawn at all. */
    onOpenProfile?: () => void;
    /**
     * Added to the bar's own classes: «Панель» draws it below 768 only
     * (`md:hidden`), on the bar itself so it stays sticky to the page.
     */
    className?: string;
}

const ICON_BUTTON =
    'inline-flex h-11 w-11 items-center justify-center rounded-md text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-ink';

/** A row of the phone menu: the rail's footer entries, with their labels back. */
const MENU_ROW =
    'flex min-h-11 w-full items-center gap-3 rounded-md px-3 text-sm font-semibold text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-ink';

export default function TopBar({
    title,
    actions,
    nav,
    active,
    onSelect,
    permissions = [],
    isExternal = false,
    userName,
    roleLabel,
    onLogout,
    onOpenProfile,
    className = '',
}: TopBarProps) {
    const navigate = useNavigate();
    const { pathname } = useLocation();
    const visible = (nav ?? []).filter(
        (item) => !item.permission || permissions.includes(item.permission),
    );
    const panelLinks = panelLinksFor(permissions, pathname, isExternal);

    // The rail's footer used to sit in this bar as four bare 44px icons. On a
    // 390px phone that is 176px of the row, and with the panel's own «Пошук»,
    // the connection state and «Зарплата» beside them the whole header came to
    // 544px: the title and the «хто ви» line under it were squeezed to nothing
    // and the bar scrolled sideways (390px pass, 27.08.2026). One button, and
    // the four get their names back on the way in.
    const [menuOpen, setMenuOpen] = useState(false);
    // «Р-27i» i-2: the menu opens from its button in 120 ms, and closes at
    // once; nothing moves under reduced motion.
    const menuMotion = usePrefersReducedMotion() ? '' : 'menu-in';
    const menuRef = useRef<HTMLDivElement>(null);

    useEffect(() => {
        if (!menuOpen) return;
        const onDown = (e: PointerEvent) => {
            if (!menuRef.current?.contains(e.target as Node)) setMenuOpen(false);
        };
        const onKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') setMenuOpen(false);
        };
        document.addEventListener('pointerdown', onDown);
        document.addEventListener('keydown', onKey);
        return () => {
            document.removeEventListener('pointerdown', onDown);
            document.removeEventListener('keydown', onKey);
        };
    }, [menuOpen]);

    const chose = (act: () => void) => () => {
        setMenuOpen(false);
        act();
    };

    return (
        <header className={`sticky top-0 z-10 border-b border-line bg-surface ${className}`}>
            <div className="flex min-h-14 items-center justify-between gap-3 px-4 py-2 lg:px-6">
                <div className="min-w-0">
                    <h1 className="truncate text-xl font-semibold tracking-tight text-ink">
                        {title}
                    </h1>
                    {/* Who is logged in — on a phone this line and the buttons
                        beside it are the only place that says so, because the
                        rail that used to carry both is not rendered at all. */}
                    {userName && (
                        <div className="truncate text-xs text-ink-muted md:hidden">
                            {userName}
                            {roleLabel ? ` · ${roleLabel}` : ''}
                        </div>
                    )}
                </div>
                <div className="flex shrink-0 items-center gap-2">
                    {actions}
                    {/* The sidebar footer, rebuilt for <768: same controls,
                        same permission gate, behind one button.
                        The owner, 21.08.2026: «в мобильной версии этого вообще нет». */}
                    <div ref={menuRef} className="relative md:hidden">
                        <button
                            type="button"
                            aria-label="Меню"
                            aria-haspopup="menu"
                            aria-expanded={menuOpen}
                            onClick={() => setMenuOpen((open) => !open)}
                            className={ICON_BUTTON}
                        >
                            <Menu size={20} aria-hidden="true" />
                        </button>
                        {menuOpen && (
                            <div
                                role="menu"
                                aria-label="Меню"
                                className={`absolute right-0 z-20 mt-1 flex w-60 origin-top-right flex-col gap-1 rounded-md border border-line bg-surface p-2 shadow-3 ${menuMotion}`}
                            >
                                {panelLinks.map(({ to, label, icon: LinkIcon }) => (
                                    <button
                                        key={to}
                                        type="button"
                                        role="menuitem"
                                        onClick={chose(() => {
                                            void navigate(to);
                                        })}
                                        className={MENU_ROW}
                                    >
                                        <LinkIcon
                                            size={20}
                                            aria-hidden="true"
                                            className="shrink-0"
                                        />
                                        {label}
                                    </button>
                                ))}
                                <ThemeToggleButton labelled />
                                {onOpenProfile && (
                                    <button
                                        type="button"
                                        role="menuitem"
                                        onClick={chose(onOpenProfile)}
                                        className={MENU_ROW}
                                    >
                                        <UserRound
                                            size={20}
                                            aria-hidden="true"
                                            className="shrink-0"
                                        />
                                        Мій профіль
                                    </button>
                                )}
                                {onLogout && (
                                    <button
                                        type="button"
                                        role="menuitem"
                                        onClick={chose(onLogout)}
                                        className={`${MENU_ROW} hover:text-danger`}
                                    >
                                        <LogOut size={20} aria-hidden="true" className="shrink-0" />
                                        Вийти
                                    </button>
                                )}
                            </div>
                        )}
                    </div>
                </div>
            </div>
            {visible.length > 0 && active && onSelect && (
                <div className="px-3 pb-2 md:hidden">
                    <Tabs
                        tabs={visible.map(({ id, label, badge, dot }) => ({
                            id,
                            label,
                            // «Ю»: an unread «Нововведення» entry about the
                            // section; a count, when there is one, wins.
                            ...(badge ? { badge } : dot ? { badge: 'нове' } : {}),
                        }))}
                        active={active}
                        onChange={onSelect}
                        label="Розділи"
                        // Twelve sections at 360px. «Оплати», the last of
                        // them, was reachable only by guessing that a swipe
                        // would move something.
                        scrollHint
                    />
                </div>
            )}
        </header>
    );
}
