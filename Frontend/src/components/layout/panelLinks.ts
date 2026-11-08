import { ClipboardCheck, Home, SlidersHorizontal, Warehouse, type LucideIcon } from 'lucide-react';

export interface PanelLink {
    /** Route the entry navigates to; doubles as the identity key. */
    to: string;
    label: string;
    /**
     * Session permission that opens the target panel — any one of a list —
     * or null when every signed-in person may go (the worker cabinet is
     * everyone's own screen).
     */
    permission: string | readonly string[] | null;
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
    // «Р-27» pass 3: the control panel and the HR page are one «Панель». Its
    // door is any item opening, so the link is offered on the rights its two
    // predecessors were; the panel itself says so if nothing opens after all.
    {
        to: '/panel',
        label: 'Панель',
        permission: ['access_control_panel', 'view_all_logs'],
        icon: SlidersHorizontal,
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
 * The links this session may follow, minus the screen it is standing on —
 * the link's own address or any address under it (`/panel/people/staff` is
 * standing on «Панель»).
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
    const opens = (permission: string | readonly string[]) =>
        typeof permission === 'string'
            ? permissions.includes(permission)
            : permission.some((right) => permissions.includes(right));
    return PANEL_LINKS.filter(
        (link) =>
            link.to !== currentPath &&
            !currentPath.startsWith(`${link.to}/`) &&
            (link.permission ? opens(link.permission) : !(isExternal && link.to === '/cabinet')),
    );
}
