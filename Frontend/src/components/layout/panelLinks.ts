import {
    CalendarDays,
    ClipboardCheck,
    Home,
    SlidersHorizontal,
    Warehouse,
    type LucideIcon,
} from 'lucide-react';

export interface PanelLink {
    /** Route the entry navigates to; doubles as the identity key. */
    to: string;
    label: string;
    /**
     * Session permission that opens the target panel, or null when every
     * signed-in person may go (the worker cabinet is everyone's own screen).
     */
    permission: string | null;
    icon: LucideIcon;
}

/**
 * Every screen a session can jump to, in one list.
 *
 * The plant's panels used to be islands: the only cross-links were
 * foreman → control panel and shell → foreman, so a «Програміст» — who holds
 * every permission there is — landed in the worker cabinet with no way to any
 * panel except typing the URL (owner, 28.08.2026). One registry, filtered by
 * the session's permissions, so a new panel is added here once instead of in
 * each shell's footer separately.
 */
const PANEL_LINKS: readonly PanelLink[] = [
    {
        to: '/control-panel',
        label: 'Панель керування',
        permission: 'access_control_panel',
        icon: SlidersHorizontal,
    },
    {
        to: '/hr-dashboard',
        label: 'HR-календар',
        permission: 'view_all_logs',
        icon: CalendarDays,
    },
    { to: '/warehouse', label: 'Склад', permission: 'view_warehouse', icon: Warehouse },
    {
        to: '/foreman-dashboard',
        label: 'Панель бригадира',
        permission: 'submit_reports',
        icon: ClipboardCheck,
    },
    { to: '/cabinet', label: 'Кабінет працівника', permission: null, icon: Home },
];

/**
 * The links this session may follow, minus the screen it is standing on.
 *
 * `isExternal` («У-1», 02.10.2026): the order partner from Dnipro has no
 * cabinet — the cabinet is a worker's own day, and he is not on the plant's
 * books — so the one link everybody gets is the one he does not.
 */
export function panelLinksFor(
    permissions: string[],
    currentPath: string,
    isExternal = false,
): PanelLink[] {
    return PANEL_LINKS.filter(
        (link) =>
            link.to !== currentPath &&
            (link.permission
                ? permissions.includes(link.permission)
                : !(isExternal && link.to === '/cabinet')),
    );
}
