import type { ReactNode } from 'react';
import { ClipboardCheck, LogOut, UserRound } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import { Tabs, ThemeToggleButton } from '@/components/ui';
import type { NavItem } from './types';

interface TopBarProps {
    title: string;
    actions?: ReactNode;
    /** Phone fallback nav (<768): rendered as a scrollable tab strip. */
    nav?: readonly NavItem[];
    active?: string;
    onSelect?: (id: string) => void;
    permissions?: string[];
    /** Below 768 the sidebar is gone, so its footer is rebuilt here. */
    userName?: string;
    roleLabel?: string;
    onLogout?: () => void;
    /** Open «Мій профіль». Absent — the control is not drawn at all. */
    onOpenProfile?: () => void;
}

const ICON_BUTTON =
    'inline-flex h-11 w-11 items-center justify-center rounded-md text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-ink';

export default function TopBar({
    title,
    actions,
    nav,
    active,
    onSelect,
    permissions = [],
    userName,
    roleLabel,
    onLogout,
    onOpenProfile,
}: TopBarProps) {
    const navigate = useNavigate();
    const visible = (nav ?? []).filter(
        (item) => !item.permission || permissions.includes(item.permission),
    );

    return (
        <header className="sticky top-0 z-10 border-b border-line bg-surface">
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
                <div className="flex shrink-0 items-center gap-1">
                    {actions}
                    {/* The sidebar footer, rebuilt for <768: same three
                        controls, same permission gate, icon-only at 44px.
                        The owner, 21.08.2026: «в мобильной версии этого вообще нет». */}
                    <div className="flex items-center gap-1 md:hidden">
                        {permissions.includes('submit_reports') && (
                            <button
                                type="button"
                                title="Панель бригадира"
                                aria-label="Панель бригадира"
                                onClick={() => navigate('/foreman-dashboard')}
                                className={ICON_BUTTON}
                            >
                                <ClipboardCheck size={20} aria-hidden="true" />
                            </button>
                        )}
                        <ThemeToggleButton />
                        {onOpenProfile && (
                            <button
                                type="button"
                                title="Мій профіль"
                                aria-label="Мій профіль"
                                onClick={onOpenProfile}
                                className={ICON_BUTTON}
                            >
                                <UserRound size={20} aria-hidden="true" />
                            </button>
                        )}
                        {onLogout && (
                            <button
                                type="button"
                                title="Вийти"
                                aria-label="Вийти"
                                onClick={onLogout}
                                className={`${ICON_BUTTON} hover:text-danger`}
                            >
                                <LogOut size={20} aria-hidden="true" />
                            </button>
                        )}
                    </div>
                </div>
            </div>
            {visible.length > 0 && active && onSelect && (
                <div className="px-3 pb-2 md:hidden">
                    <Tabs
                        tabs={visible.map(({ id, label, badge }) => ({
                            id,
                            label,
                            ...(badge ? { badge } : {}),
                        }))}
                        active={active}
                        onChange={onSelect}
                    />
                </div>
            )}
        </header>
    );
}
