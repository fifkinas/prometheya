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
    /**
     * Open «Мій профіль» — contacts and the list of signed-in devices.
     *
     * A callback rather than the dialog itself: `components/` does not import
     * from `features/`, and the three screens that mount this shell each own
     * their own copy of the modal. Optional so a shell rendered without one
     * simply has no profile control, which is what the tests do.
     */
    onOpenProfile?: () => void;
    permissions: string[];
    /** An outside partner («У-1»): no «Кабінет працівника» link. */
    isExternal?: boolean;
    /**
     * On a computer (`lg` and up) the shell is exactly the viewport's height
     * and its content area a flex column that never scrolls: the section
     * inside fills what the top bar leaves by layout («И-6i», «Розподіл»).
     * Below `lg` nothing changes and the page scrolls as every section's does.
     */
    fill?: boolean;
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
        onOpenProfile,
        permissions,
        isExternal = false,
        fill = false,
        children,
    } = props;
    return (
        <div
            className={`flex min-h-screen w-full bg-canvas text-ink ${fill ? 'lg:h-dvh lg:min-h-0' : ''}`}
        >
            <Sidebar
                nav={nav}
                active={active}
                onSelect={onSelect}
                userName={userName}
                roleLabel={roleLabel}
                onLogout={onLogout}
                // Spread, not `onOpenProfile={onOpenProfile}`:
                // exactOptionalPropertyTypes is on, so an explicit `undefined`
                // is not the same thing as an absent optional prop.
                {...(onOpenProfile && { onOpenProfile })}
                permissions={permissions}
                isExternal={isExternal}
            />
            <div className={`flex min-w-0 flex-1 flex-col ${fill ? 'lg:min-h-0' : ''}`}>
                <TopBar
                    title={title}
                    actions={actions}
                    nav={nav}
                    active={active}
                    onSelect={onSelect}
                    permissions={permissions}
                    isExternal={isExternal}
                    userName={userName}
                    roleLabel={roleLabel}
                    onLogout={onLogout}
                    {...(onOpenProfile && { onOpenProfile })}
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
                    className={`animate-rise flex-1 px-4 py-4 lg:px-6 lg:py-6 ${fill ? 'lg:flex lg:min-h-0 lg:flex-col' : ''}`}
                >
                    {children}
                </div>
            </div>
        </div>
    );
}
