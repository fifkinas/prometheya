import { useEffect, useRef, useState } from 'react';
import { ChevronDown, LogOut, UserRound } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import { Avatar, Button, ThemeToggleButton } from '@/components/ui';
import { useMotionAllowed } from '@/hooks/useMotionAllowed';
import type { PanelLink } from '@/components/layout/panelLinks';

import PanelDayControl from './PanelDayControl';
import { panelDateParts } from './panelDate';
import { usePanelDay } from './panelDay';

/**
 * Whether the page has moved under the bar. The panel scrolls the window
 * (`index.css`: the scroll lives on <html>), so the window's offset says it.
 */
function useScrolledUnder(): boolean {
    const [under, setUnder] = useState(() => typeof window !== 'undefined' && window.scrollY > 0);
    useEffect(() => {
        const read = () => setUnder(window.scrollY > 0);
        read();
        window.addEventListener('scroll', read, { passive: true });
        return () => window.removeEventListener('scroll', read);
    }, []);
    return under;
}

interface PanelHeaderProps {
    /** The minute clock, lifted into `PanelApp` with the panel's day («Р-27m»). */
    now: Date;
    fullName: string;
    roleLabel: string;
    /** The other screens this session may open, for the viewer's own menu. */
    links: readonly PanelLink[];
    onOpenProfile: () => void;
    onLogout: () => void;
}

const MENU_ROW =
    'flex min-h-11 w-full items-center gap-3 rounded-md px-3 text-sm font-semibold text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-ink';

/**
 * The bar of S8 from 768 px up: «Promethea · цех батарей», the day and the
 * clock — the day a control since «Р-27m» (`PanelDayControl`) — then who is
 * signed in and «Вийти».
 *
 * The face and the name are one control («A face is a control»): they open the
 * viewer's own menu — «Мій профіль», the theme, the other screens — which the
 * old sidebar's footer carried. «Вийти» stays on the bar, as the picture has it.
 *
 * «Р-27f»: once the page has scrolled under it the bar turns to glass (the
 * approved recipe, `glass` in index.css) with its one hairline; at rest it is
 * the canvas. The bar is the only glass on a desktop panel.
 */
export default function PanelHeader({
    now,
    fullName,
    roleLabel,
    links,
    onOpenProfile,
    onLogout,
}: PanelHeaderProps) {
    const navigate = useNavigate();
    const { time } = panelDateParts(now);
    const { isToday } = usePanelDay();
    const under = useScrolledUnder();
    const [menuOpen, setMenuOpen] = useState(false);
    // «Р-27i» i-2: the menu opens from its button in 120 ms, and closes at
    // once; nothing moves under reduced motion.
    const menuMotion = useMotionAllowed() ? 'menu-in' : '';
    const menuRef = useRef<HTMLDivElement>(null);

    useEffect(() => {
        if (!menuOpen) return;
        const onDown = (event: PointerEvent) => {
            if (!menuRef.current?.contains(event.target as Node)) setMenuOpen(false);
        };
        const onKey = (event: KeyboardEvent) => {
            if (event.key === 'Escape') setMenuOpen(false);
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
        <header
            data-testid="panel-header"
            data-under={under ? 'true' : undefined}
            className="sticky top-0 z-10 hidden min-h-15 min-w-0 items-center gap-4 border-b border-line bg-canvas px-6 py-2.5 data-[under=true]:glass data-[under=true]:border-glass-edge md:flex rail:min-h-16"
        >
            <span className="shrink-0 whitespace-nowrap text-[15px] text-ink-muted">
                <b lang="en" className="font-bold text-ink">
                    Promethea
                </b>
                {/* Gives way to «не сьогодні» below 1280 px («Р-27m»). */}
                <span className={isToday ? 'hidden lg:inline' : 'hidden xl:inline'}>
                    {' '}
                    · цех батарей
                </span>
            </span>
            {/* «Р-27m»: the day is the panel's, and the bar is where it changes. */}
            <PanelDayControl time={time} />
            <span className="flex-1" />
            <div ref={menuRef} className="relative min-w-0">
                <button
                    type="button"
                    aria-haspopup="menu"
                    aria-expanded={menuOpen}
                    aria-label={`${fullName}, ${roleLabel}: меню`}
                    onClick={() => setMenuOpen((open) => !open)}
                    className="flex min-h-11 min-w-0 items-center gap-2.5 rounded-md px-2 text-left transition-colors duration-100 hover:bg-surface-hover"
                >
                    <Avatar name={fullName} size="sm" />
                    <span className="min-w-0">
                        <b className="block truncate text-sm font-[650] text-ink">{fullName}</b>
                        <small className="block truncate text-[12.5px] text-ink-subtle">
                            {roleLabel}
                        </small>
                    </span>
                    <ChevronDown
                        size={16}
                        aria-hidden="true"
                        className="shrink-0 text-ink-subtle"
                    />
                </button>
                {menuOpen && (
                    <div
                        role="menu"
                        aria-label="Меню"
                        className={`absolute right-0 z-20 mt-1 flex w-60 origin-top-right flex-col gap-1 rounded-md border border-line bg-surface p-2 shadow-3 ${menuMotion}`}
                    >
                        <button
                            type="button"
                            role="menuitem"
                            onClick={chose(onOpenProfile)}
                            className={MENU_ROW}
                        >
                            <UserRound size={20} aria-hidden="true" className="shrink-0" />
                            Мій профіль
                        </button>
                        {links.map(({ to, label, icon: LinkIcon }) => (
                            <button
                                key={to}
                                type="button"
                                role="menuitem"
                                onClick={chose(() => void navigate(to))}
                                className={MENU_ROW}
                            >
                                <LinkIcon size={20} aria-hidden="true" className="shrink-0" />
                                {label}
                            </button>
                        ))}
                        <ThemeToggleButton labelled />
                    </div>
                )}
            </div>
            <Button variant="ghost" size="md" onClick={onLogout} className="shrink-0">
                <LogOut size={16} aria-hidden="true" />
                Вийти
            </Button>
        </header>
    );
}
