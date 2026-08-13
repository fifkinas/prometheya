import { ClipboardCheck, LogOut } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import { ThemeToggleButton } from '@/components/ui';
import type { NavItem } from './types';

interface SidebarProps {
    nav: NavItem[];
    active: string;
    onSelect: (id: string) => void;
    userName: string;
    roleLabel: string;
    onLogout: () => void;
    permissions: string[];
}

/**
 * ≥1024: 240px rail with labels. 768–1023: 64px icon rail (labels hidden,
 * title attr carries them). <768: not rendered — TopBar's tab strip takes
 * over. The permission filter hides sections the session may not open; the
 * server still enforces on every request.
 */
export default function Sidebar({
    nav,
    active,
    onSelect,
    userName,
    roleLabel,
    onLogout,
    permissions,
}: SidebarProps) {
    const navigate = useNavigate();
    const visible = nav.filter(
        (item) => !item.permission || permissions.includes(item.permission),
    );

    return (
        <aside className="hidden md:flex md:w-16 lg:w-60 shrink-0 flex-col border-r border-line bg-surface">
            <div className="px-3 py-5 lg:px-5">
                <span className="hidden lg:block text-base font-semibold tracking-tight text-ink">
                    Прометея
                </span>
                <span
                    className="lg:hidden block text-center text-base font-semibold text-accent-text"
                    aria-hidden="true"
                >
                    П
                </span>
            </div>

            <nav aria-label="Розділи панелі" className="flex flex-1 flex-col gap-1 px-2 lg:px-3">
                {visible.map(({ id, label, icon: Icon }) => {
                    const selected = id === active;
                    return (
                        <button
                            key={id}
                            title={label}
                            aria-current={selected ? 'page' : undefined}
                            onClick={() => onSelect(id)}
                            className={`flex items-center gap-3 rounded-md px-3 py-2.5 text-sm font-semibold transition-colors duration-100 ${
                                selected
                                    ? 'bg-accent/10 text-accent-text'
                                    : 'text-ink-muted hover:bg-surface-hover hover:text-ink'
                            }`}
                        >
                            <Icon size={20} aria-hidden="true" className="shrink-0" />
                            <span className="hidden lg:inline">{label}</span>
                        </button>
                    );
                })}
            </nav>

            <div className="flex flex-col gap-1 border-t border-line p-2 lg:p-3">
                <button
                    title="Панель бригадира"
                    onClick={() => navigate('/foreman-dashboard')}
                    className="flex items-center gap-3 rounded-md px-3 py-2.5 text-sm font-semibold text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-ink"
                >
                    <ClipboardCheck size={20} aria-hidden="true" className="shrink-0" />
                    <span className="hidden lg:inline">Панель бригадира</span>
                </button>
                <div className="hidden lg:flex items-center justify-between gap-2 px-3 py-2">
                    <div className="min-w-0">
                        <div className="truncate text-sm font-semibold text-ink">{userName}</div>
                        <div className="overline">{roleLabel}</div>
                    </div>
                    <ThemeToggleButton />
                </div>
                <button
                    title="Вийти"
                    onClick={onLogout}
                    className="flex items-center gap-3 rounded-md px-3 py-2.5 text-sm font-semibold text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-danger"
                >
                    <LogOut size={20} aria-hidden="true" className="shrink-0" />
                    <span className="hidden lg:inline">Вийти</span>
                </button>
            </div>
        </aside>
    );
}
