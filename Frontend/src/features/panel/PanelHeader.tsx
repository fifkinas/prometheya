import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ChevronDown, LogOut, UserRound } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import { Avatar, Button, ThemeToggleButton } from '@/components/ui';
import type { PanelLink } from '@/components/layout/panelLinks';

import { panelDateParts } from './panelDate';

/** The wall clock, to the minute: wakes on the minute's turn, not on a poll. */
function useMinuteClock(): Date {
    const [now, setNow] = useState(() => new Date());
    useEffect(() => {
        let timer: ReturnType<typeof setTimeout>;
        const arm = () => {
            const current = new Date();
            const wait = 60_000 - (current.getSeconds() * 1000 + current.getMilliseconds());
            timer = setTimeout(() => {
                setNow(new Date());
                arm();
            }, wait);
        };
        arm();
        return () => clearTimeout(timer);
    }, []);
    return now;
}

interface PanelHeaderProps {
    fullName: string;
    roleLabel: string;
    /** Search and the connection state, for a viewer whose sections read the floor. */
    actions?: ReactNode;
    /** The other screens this session may open, for the viewer's own menu. */
    links: readonly PanelLink[];
    onOpenProfile: () => void;
    onLogout: () => void;
}

const MENU_ROW =
    'flex min-h-11 w-full items-center gap-3 rounded-md px-3 text-sm font-semibold text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-ink';

/**
 * The bar of S8 from 768 px up: «Прометея · цех батарей», the day and the
 * clock, then who is signed in and «Вийти».
 *
 * The face and the name are one control («A face is a control»): they open the
 * viewer's own menu — «Мій профіль», the theme, the other screens — which the
 * old sidebar's footer carried. «Вийти» stays on the bar, as the picture has it.
 */
export default function PanelHeader({
    fullName,
    roleLabel,
    actions,
    links,
    onOpenProfile,
    onLogout,
}: PanelHeaderProps) {
    const navigate = useNavigate();
    const { date, time } = panelDateParts(useMinuteClock());
    const [menuOpen, setMenuOpen] = useState(false);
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
            className="sticky top-0 z-10 hidden min-h-15 min-w-0 items-center gap-4 border-b border-line bg-canvas px-6 py-2.5 md:flex rail:min-h-16"
        >
            <span className="shrink-0 whitespace-nowrap text-[15px] text-ink-muted">
                <b className="font-bold text-ink">Прометея</b>
                <span className="hidden lg:inline"> · цех батарей</span>
            </span>
            <span className="tnum min-w-0 truncate text-sm text-ink-subtle">
                <span className="hidden lg:inline">{date} · </span>
                <time>{time}</time>
            </span>
            <span className="flex-1" />
            {actions}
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
                        className="absolute right-0 z-20 mt-1 flex w-60 flex-col gap-1 rounded-md border border-line bg-surface p-2 shadow-3"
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
