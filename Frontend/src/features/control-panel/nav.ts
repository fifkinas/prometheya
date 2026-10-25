import {
    AlertTriangle,
    BatteryCharging,
    BookOpen,
    ClipboardList,
    Computer,
    DoorOpen,
    Factory,
    Headphones,
    History,
    LayoutDashboard,
    LayoutGrid,
    Package,
    Printer,
    Server,
    Wallet,
    Settings,
    ShieldCheck,
    Users,
} from 'lucide-react';

import type { NavItem } from '@/components/layout/types';
import { FULL_AUTHORITY_RANK, SUPERVISOR_RANK } from '@/lib/roles';

// One nav config drives the sidebar (≥768) and the TopBar tab strip (<768).
// The permission on each item only hides the section from the chrome — the
// server still enforces on every request behind it.
//
// `as const satisfies` rather than a plain annotation: TabId is derived from
// this list below, and the two used to be written out separately. They drifted
// — «Принтери» was in the list and not in the type, so the type that
// usePersistentState<TabId> is parameterised by named a set of sections that
// did not match the sections that exist.
//
// Its own module because the global search needs the same list: a result has
// to say which section holds it, and the palette is what ControlPanel renders,
// so reading it back out of ControlPanel would be a cycle.
export const NAV = [
    { id: 'main', label: 'Огляд', icon: LayoutDashboard, permission: 'view_all_logs' },
    // «КЯ-4» (25.10.2026): the floor on its own, for whoever reads it without
    // «Огляд» — «Старший», whose bundle opens this one section to mark a
    // defect and credit a scan. A holder of view_all_logs reads the same panel
    // inside «Огляд», so it is not drawn twice.
    {
        id: 'production',
        label: 'Виробництво',
        icon: Factory,
        permission: 'view_production',
        withoutPermission: 'view_all_logs',
    },
    { id: 'quality', label: 'Якість', icon: AlertTriangle, permission: 'view_all_logs' },
    { id: 'warehouse', label: 'Склад', icon: Package, permission: 'view_warehouse' },
    { id: 'batteries', label: 'Батареї', icon: BatteryCharging, permission: 'view_all_logs' },
    // The orders from Dnipro («У-2», 02.10.2026): the partner's one section and
    // the director's. MANAGE_ORDERS, the right every /api/v1/orders route checks.
    { id: 'orders', label: 'Замовлення', icon: ClipboardList, permission: 'manage_orders' },
    { id: 'people', label: 'Люди', icon: Users, permission: 'view_all_logs' },
    // «Розподіл персоналу» («И-6e», 16.10.2026): the board as a section, by
    // rank and not by a right — the owner gave it to the shift lead and up in
    // «Х», and its routes check exactly that (`RequireRank(5)`).
    { id: 'personnel', label: 'Розподіл', icon: LayoutGrid, minRank: SUPERVISOR_RANK },
    // «Прохідна» («ХК-6», 18.10.2026): the door's day beside the mark. Rank 5
    // AND the live attendance board's right — the one /api/v1/hik/events/day
    // checks (decision D9: no right of its own for one tab).
    {
        id: 'door',
        label: 'Прохідна',
        icon: DoorOpen,
        permission: 'view_all_logs',
        minRank: SUPERVISOR_RANK,
    },
    // export_salary, the same right the payroll workbook is behind: this IS
    // salary information, and the owner hands that right out without a deploy,
    // from «Системні ролі».
    { id: 'payments', label: 'Оплати', icon: Wallet, permission: 'export_salary' },
    { id: 'print', label: 'Друк', icon: Printer, permission: 'print_labels' },
    // The instructions knowledge base («З-11»): writing it is MANAGE_SYSTEM's,
    // the same right every write route under /api/v1/instructions checks.
    { id: 'instructions', label: 'Інструкції', icon: BookOpen, permission: 'manage_system' },
    // Its own right since 24.09.2026 («Р-16»), split off manage_system so a
    // group leader can run the machines; every former holder was seeded it.
    { id: 'printers', label: 'Принтери', icon: Settings, permission: 'manage_printers' },
    { id: 'audio', label: 'Звук', icon: Headphones, permission: 'manage_system' },
    // The server itself («К-N13»): its load now, the rest of «И-1» later.
    // MANAGE_SYSTEM, the right GET /director/host-load checks.
    { id: 'system', label: 'Система', icon: Server, permission: 'manage_system' },
    // «Нововведення» («Ю», 17.10.2026): every change with its date, time and
    // author, and the Excel for a period — the director's and the programmer's,
    // by rank, as GET /director/changes/export.xlsx checks (`RequireRank(6)`).
    { id: 'changes', label: 'Нововведення', icon: History, minRank: FULL_AUTHORITY_RANK },
    // Every PC of the plant and what hangs on it («С-3», 27.09.2026). Its own
    // right, held by the director and the programmer only — the owner's
    // «только у элиты» of 19.09.
    { id: 'devices', label: 'Пристрої', icon: Computer, permission: 'manage_devices' },
    // Its own right since 24.09.2026 («Р-16»), the one GET /director/action-logs
    // checks — never view_all_logs, which every foreman holds (audit L-1).
    { id: 'audit', label: 'Журнал', icon: ShieldCheck, permission: 'view_action_logs' },
] as const satisfies readonly NavItem[];

/** Exactly the sections that exist, because it is read off the list of them. */
export type TabId = (typeof NAV)[number]['id'];

/** The Ukrainian name of a section, for saying where a search hit lives. */
export const sectionLabel = (id: TabId): string =>
    NAV.find((item) => item.id === id)?.label ?? 'Панель керування';

/**
 * Does a section open for these rights, this bundle list and this rank?
 *
 * The panel and the dossier ask the same three questions: the section's own
 * right (and, for «Виробництво», the right that draws it inside «Огляд»
 * instead, «КЯ-4»), its id on the bundle's list when the bundle was narrowed
 * («Р-16»), and — for a section behind a rank («И-6e») — the rank. An unknown rank opens
 * no rank-gated section: never listed for somebody it would refuse.
 */
export const opensSection = (
    item: NavItem,
    permissions: readonly string[],
    allowed?: readonly string[] | null,
    rank?: number,
): boolean =>
    (!item.permission || permissions.includes(item.permission)) &&
    (!item.withoutPermission || !permissions.includes(item.withoutPermission)) &&
    (!allowed || allowed.includes(item.id)) &&
    (item.minRank === undefined || (rank !== undefined && rank >= item.minRank));

/**
 * The sections a given set of rights opens, in nav order («Л-2d», fix 5).
 *
 * Two screens ask this and must not answer it differently: the panel itself,
 * which has to say something other than a blank page when the answer is empty,
 * and the dossier's rights matrix, where «Відкриває панель керування» has to
 * name what it would actually open for THIS person — a right that opens a door
 * onto nothing is the switch the owner reported as doing nothing.
 *
 * `allowed` is the bundle's own section list («Р-16»), null or absent for
 * «every one the rights open»: the panel draws the overlap of the two, so the
 * row must name the overlap too. `rank` is the person's step: without it a
 * section behind a rank is left out.
 */
export const sectionsFor = (
    permissions: readonly string[],
    allowed?: readonly string[] | null,
    rank?: number,
): string[] =>
    NAV.filter((item: NavItem) => opensSection(item, permissions, allowed, rank)).map(
        (item) => item.label,
    );
