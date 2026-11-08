import {
    ClipboardCheck,
    Contact,
    Factory,
    KeyRound,
    LayoutDashboard,
    LockKeyhole,
    Settings,
    ShieldCheck,
    Users,
    Warehouse,
    type LucideIcon,
} from 'lucide-react';

import type { NavItem } from '@/components/layout/types';
import { NAV, type TabId } from '@/features/control-panel/nav';

/**
 * The registry of the one panel «Панель» («Р-27», pass 3; P-79, the owner
 * 06.11.2026: «и в коде, и на деле» — no separate pages for the foreman, the
 * management and the people).
 *
 * Eight sections in the order the owner approved them on S8 («Огляд»,
 * «Зміна», «Люди», «Виробництво», «Якість», «Склад», «Система», «Безпека»),
 * and under them every screen the three old pages had: the seventeen sections
 * of the former control panel with their ids unchanged (`NAV`, the list a
 * bundle's section list names, «Р-16»), the foreman's panel as «Зміна», the HR
 * page's body as «Штат» in «Люди», and the access cards of «Система» as
 * «Доступи й ключі» in «Безпека».
 *
 * A section is drawn when at least one of its items opens; an item opens by
 * the same three questions the control panel asked (its right, the bundle's
 * list, the rank — `opensSection`), and every former control-panel item also
 * behind the door it stood behind, `access_control_panel`. The server still
 * refuses every route behind an item on its own.
 */

/** An item's id: one of the seventeen, or one of the three pages brought in. */
export type PanelItemId = TabId | 'shift' | 'staff' | 'security';

export interface PanelItem extends NavItem {
    id: PanelItemId;
    /** Opens on any one of these rights (two cards, two rights: «Безпека»). */
    anyPermission?: readonly string[];
    /**
     * Behind the panel's door, `access_control_panel`: every former
     * control-panel section is. «Зміна» and «Штат» never were — the foreman
     * and HR opened their own pages without it.
     */
    behindDoor: boolean;
    /**
     * The id a bundle's narrowed list names this item by («Р-16»), or null
     * when the list does not apply. The lists hold the seventeen ids, so the
     * items brought in answer to the id of the section they came out of:
     * «Доступи й ключі» to `system`, «Штат» to `people`. The list narrows and
     * never widens.
     */
    listedAs: TabId | null;
}

export interface PanelSection {
    /** Never equal to an item id: both name a tab and a tab panel. */
    id: string;
    /** The address: `/panel/<path>/<item>`. */
    path: string;
    label: string;
    icon: LucideIcon;
    items: readonly PanelItem[];
}

/** One of the seventeen, as it was, now behind the door and on the list. */
function former(id: TabId): PanelItem {
    const item = NAV.find((entry) => entry.id === id);
    if (!item) throw new Error(`nav.ts has no section «${id}»`);
    return { ...item, behindDoor: true, listedAs: id };
}

/** «Зміна»: the foreman's panel, opened by the right the shift report needs. */
const SHIFT: PanelItem = {
    id: 'shift',
    label: 'Зміна',
    icon: ClipboardCheck,
    permission: 'submit_reports',
    behindDoor: false,
    listedAs: null,
};

/** «Штат»: the HR page's body, opened by the right that page asked for. */
const STAFF: PanelItem = {
    id: 'staff',
    label: 'Штат',
    icon: Contact,
    permission: 'view_all_logs',
    behindDoor: false,
    listedAs: 'people',
};

/**
 * «Доступи й ключі»: the cards of «Система» whose subject is access — the
 * registry of shared accesses and offboarding («И-5b», `manage_accesses`)
 * and the Hik-Connect keys («ХК-3», `manage_system`). Either right opens it;
 * each card inside keeps its own.
 */
const SECURITY: PanelItem = {
    id: 'security',
    label: 'Доступи й ключі',
    icon: KeyRound,
    anyPermission: ['manage_accesses', 'manage_system'],
    behindDoor: true,
    listedAs: 'system',
};

export const PANEL_SECTIONS: readonly PanelSection[] = [
    {
        id: 'sec-overview',
        path: 'overview',
        label: 'Огляд',
        icon: LayoutDashboard,
        items: [former('main'), former('changes'), former('audit')],
    },
    { id: 'sec-shift', path: 'shift', label: 'Зміна', icon: ClipboardCheck, items: [SHIFT] },
    {
        id: 'sec-people',
        path: 'people',
        label: 'Люди',
        icon: Users,
        items: [former('people'), former('personnel'), former('payments'), STAFF],
    },
    {
        id: 'sec-production',
        path: 'production',
        label: 'Виробництво',
        icon: Factory,
        items: [
            former('production'),
            former('batteries'),
            former('orders'),
            former('print'),
            former('instructions'),
        ],
    },
    {
        id: 'sec-quality',
        path: 'quality',
        label: 'Якість',
        icon: ShieldCheck,
        items: [former('quality')],
    },
    {
        id: 'sec-warehouse',
        path: 'warehouse',
        label: 'Склад',
        icon: Warehouse,
        items: [former('warehouse')],
    },
    {
        id: 'sec-system',
        path: 'system',
        label: 'Система',
        icon: Settings,
        items: [former('system'), former('printers'), former('audio'), former('devices')],
    },
    {
        id: 'sec-security',
        path: 'security',
        label: 'Безпека',
        icon: LockKeyhole,
        items: [former('door'), SECURITY],
    },
];

/** Every item of the panel, in the order the sections draw them. */
export const PANEL_ITEMS: readonly PanelItem[] = PANEL_SECTIONS.flatMap((s) => s.items);

/** What decides whether an item opens: the session's own answer. */
export interface PanelRights {
    permissions: readonly string[];
    /** The bundle's narrowed section list («Р-16»), or null for every one. */
    allowed?: readonly string[] | null;
    /** The bundle's rank; unknown opens no item behind a rank. */
    rank?: number | null;
}

/**
 * Does this item open for these rights?
 *
 * For the seventeen this is exactly `opensSection` plus the door; for the
 * three brought in, the right their page checked.
 */
export function opensItem(item: PanelItem, { permissions, allowed, rank }: PanelRights): boolean {
    const has = (right: string) => permissions.includes(right);
    return (
        (!item.permission || has(item.permission)) &&
        (!item.anyPermission || item.anyPermission.some(has)) &&
        (!item.withoutPermission || !has(item.withoutPermission)) &&
        (!item.behindDoor || has('access_control_panel')) &&
        (item.listedAs === null || !allowed || allowed.includes(item.listedAs)) &&
        (item.minRank === undefined || (rank != null && rank >= item.minRank))
    );
}

/** The sections this session opens, each with only its open items. */
export function openSections(rights: PanelRights): PanelSection[] {
    return PANEL_SECTIONS.map((section) => ({
        ...section,
        items: section.items.filter((item) => opensItem(item, rights)),
    })).filter((section) => section.items.length > 0);
}

/** The section an item lives in. */
export function sectionOf(id: PanelItemId): PanelSection | undefined {
    return PANEL_SECTIONS.find((section) => section.items.some((item) => item.id === id));
}

/** The item's address in the panel. */
export function itemPath(id: PanelItemId): string {
    const section = sectionOf(id);
    return section ? `/panel/${section.path}/${id}` : '/panel';
}

/**
 * Where an item lives, in words: «Виробництво › Замовлення», or the bare
 * name when the section and its one item share it («Склад»).
 */
export function sectionLabel(id: PanelItemId): string {
    const section = sectionOf(id);
    const item = section?.items.find((entry) => entry.id === id);
    if (!section || !item) return 'Панель';
    return item.label === section.label ? section.label : `${section.label} › ${item.label}`;
}

/**
 * What `access_control_panel` would open for these rights («Л-2d», fix 5), as
 * «Section › Item» labels in the panel's order.
 *
 * The dossier's «Відкриває панель керування» row asks it before the tick is
 * set, so the door is assumed open; the items that never stood behind it
 * («Зміна», «Штат») are not the door's to name. `allowed` is the bundle's own
 * list, `rank` the person's step: without it an item behind a rank is left out.
 */
export function sectionsFor(
    permissions: readonly string[],
    allowed?: readonly string[] | null,
    rank?: number,
): string[] {
    const rights: PanelRights = {
        permissions: [...permissions, 'access_control_panel'],
        allowed: allowed ?? null,
        rank: rank ?? null,
    };
    return PANEL_ITEMS.filter((item) => item.behindDoor && opensItem(item, rights)).map((item) =>
        sectionLabel(item.id),
    );
}
