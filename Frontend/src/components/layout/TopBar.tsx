import type { ReactNode } from 'react';

import { Tabs } from '@/components/ui';
import type { NavItem } from './types';

interface TopBarProps {
    title: string;
    actions?: ReactNode;
    /** Phone fallback nav (<768): rendered as a scrollable tab strip. */
    nav?: NavItem[];
    active?: string;
    onSelect?: (id: string) => void;
    permissions?: string[];
}

export default function TopBar({
    title,
    actions,
    nav,
    active,
    onSelect,
    permissions = [],
}: TopBarProps) {
    const visible = (nav ?? []).filter(
        (item) => !item.permission || permissions.includes(item.permission),
    );

    return (
        <header className="sticky top-0 z-10 border-b border-line bg-surface/90 backdrop-blur">
            <div className="flex h-14 items-center justify-between gap-3 px-4 lg:px-6">
                <h1 className="truncate text-xl font-semibold tracking-tight text-ink">{title}</h1>
                <div className="flex shrink-0 items-center gap-2">{actions}</div>
            </div>
            {visible.length > 0 && active && onSelect && (
                <div className="px-3 pb-2 md:hidden">
                    <Tabs
                        tabs={visible.map(({ id, label }) => ({ id, label }))}
                        active={active}
                        onChange={onSelect}
                    />
                </div>
            )}
        </header>
    );
}
