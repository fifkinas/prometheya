import type { ReactNode } from 'react';

import Sidebar from './Sidebar';
import TopBar from './TopBar';
import type { NavItem } from './types';

interface AppShellProps {
    nav: readonly NavItem[];
    active: string;
    onSelect: (id: string) => void;
    title: string;
    actions?: ReactNode;
    userName: string;
    roleLabel: string;
    onLogout: () => void;
    permissions: string[];
    children: ReactNode;
}

export default function AppShell(props: AppShellProps) {
    const {
        nav,
        active,
        onSelect,
        title,
        actions,
        userName,
        roleLabel,
        onLogout,
        permissions,
        children,
    } = props;
    return (
        <div className="flex min-h-screen w-full bg-canvas text-ink">
            <Sidebar
                nav={nav}
                active={active}
                onSelect={onSelect}
                userName={userName}
                roleLabel={roleLabel}
                onLogout={onLogout}
                permissions={permissions}
            />
            <div className="flex min-w-0 flex-1 flex-col">
                <TopBar
                    title={title}
                    actions={actions}
                    nav={nav}
                    active={active}
                    onSelect={onSelect}
                    permissions={permissions}
                    userName={userName}
                    roleLabel={roleLabel}
                    onLogout={onLogout}
                />
                {/* A <div>, not <main>: App.tsx already renders the single <main>
                    landmark around every route, and a second one fails
                    Lighthouse's landmark-one-main (sanctioned deviation in the
                    phase spec).

                    It is also the panel the phone tab strip switches. Every
                    tab advertises `aria-controls="panel-{id}"`, and until this
                    id existed that reference landed nowhere — a critical axe
                    violation, and a screen reader with no way to follow a tab
                    to what it opened. */}
                <div
                    id={`panel-${active}`}
                    role="tabpanel"
                    aria-labelledby={`tab-${active}`}
                    tabIndex={0}
                    className="animate-rise flex-1 px-4 py-4 lg:px-6 lg:py-6"
                >
                    {children}
                </div>
            </div>
        </div>
    );
}
