import {
    Archive,
    BatteryCharging,
    BookOpen,
    CalendarCheck,
    ClipboardCheck,
    ClipboardList,
    Computer,
    Cpu,
    Factory,
    FileSpreadsheet,
    Gauge,
    GitCompare,
    GraduationCap,
    Hammer,
    Headphones,
    History,
    KeyRound,
    LayoutDashboard,
    LayoutGrid,
    LibraryBig,
    LineChart,
    ListOrdered,
    LockKeyhole,
    Map as MapIcon,
    MessageSquare,
    Package,
    Palette,
    Printer,
    Puzzle,
    ScanLine,
    Settings,
    ShieldAlert,
    ShieldCheck,
    SlidersHorizontal,
    Sun,
    Table2,
    Tags,
    Timer,
    Truck,
    UserRound,
    Users,
    Wallet,
    Warehouse,
    type LucideIcon,
} from 'lucide-react';

import { NAV, type TabId } from '@/features/control-panel/nav';

/**
 * The registry of the one panel «Панель» («Р-27d», pass 3d-3; P-105b).
 *
 * Ten sections and under each ONE row of tabs (R1) — the sidebar and the tab
 * row are the only two levels. A tab is named by what it shows (R2); a thing
 * lives in one place (R3); rights only hide (R6).
 *
 * **Sources.** The rights that open a tab are the rights that opened the
 * screen it shows before the move: the twenty-one items of the eight-section
 * panel (the seventeen of `nav.ts`, «Зміна», «Штат» and «Доступи й ключі»).
 * They stay here as `SOURCES`, unchanged, because a bundle's narrowed list
 * («Р-16») still names those ids and the server still checks those rights.
 * A tab is made of parts; each part opens by one source (plus the rights the
 * screen inside it asked for) and names the screens it draws. The parity
 * test (`sections.parity.test.ts`, R8) holds every shape of today to the
 * screens it opened before, part by part.
 *
 * The server refuses every route behind a tab on its own; nothing here widens
 * what anybody may open.
 */

/** An item of the eight-section panel, by the id a bundle's list names it. */
export type SourceId = TabId | 'shift' | 'staff' | 'security' | 'floor' | 'assistant';

/** The rule one source opened by — exactly the rule of its item before the move. */
export interface PanelSource {
    id: SourceId;
    permission?: string;
    /** Opens on any one of these rights. */
    anyPermission?: readonly string[];
    /** Shut while the session holds this right («Виробництво» on its own, «КЯ-4»). */
    withoutPermission?: string;
    minRank?: number;
    /** Behind the panel's door, `access_control_panel`. */
    behindDoor: boolean;
    /** The id a bundle's narrowed list names it by, or null when the list does not apply. */
    listedAs: TabId | null;
}

/** A screen a part draws, for the parity test; it may ask for more rights of its own. */
export interface ScreenUse {
    screen: string;
    needs?: readonly string[];
}

/**
 * One part of a tab: what opens it and what it draws. A tab opens when any of
 * its parts does; the body draws the open parts (`PanelItemBody`).
 */
export interface TabPart {
    /** Unique within its tab; the body asks for parts by it. */
    id: string;
    source: SourceId;
    /** Further rights, all of them — the ones the screen inside asked for. */
    needs?: readonly string[];
    /** An alternative: shut while this other source opens (it draws the same thing). */
    unless?: SourceId;
    screens: readonly (string | ScreenUse)[];
}

/**
 * The shape the content area holds while a tab's screen is on its way
 * («Р-27i», m2): rows, a few cards over a block, or a form's fields.
 */
export type SkeletonShape = 'table' | 'cards' | 'form';

export interface PanelTab {
    /** Stable English key: the address is `/panel/<section>/<key>`. */
    key: string;
    /** What the screen looks like while it loads, so the page keeps its height. */
    skeleton: SkeletonShape;
    label: string;
    icon: LucideIcon;
    parts: readonly TabPart[];
}

export interface PanelSection {
    /** Never equal to a tab's id: both name a tab and a tab panel. */
    id: string;
    /** The address: `/panel/<path>/<tab>`. */
    path: string;
    label: string;
    icon: LucideIcon;
    tabs: readonly PanelTab[];
}

/** A section as one session sees it: only its open tabs, each with its open parts. */
export interface OpenTab extends PanelTab {
    /** The ids of the parts that open for this session. */
    open: readonly string[];
}
export interface OpenSection extends Omit<PanelSection, 'tabs'> {
    tabs: readonly OpenTab[];
}

// --- the sources -----------------------------------------------------------

/** The seventeen as `nav.ts` holds them: behind the door, on the bundle's list. */
const NAV_SOURCES = NAV.map((item): PanelSource => ({
    id: item.id,
    ...('permission' in item && { permission: item.permission }),
    ...('withoutPermission' in item && { withoutPermission: item.withoutPermission }),
    ...('minRank' in item && { minRank: item.minRank }),
    behindDoor: true,
    listedAs: item.id,
}));

export const SOURCES: Readonly<Record<SourceId, PanelSource>> = Object.fromEntries([
    ...NAV_SOURCES.map((source) => [source.id, source]),
    // The foreman's panel: the right the shift report needs, never behind the door.
    ['shift', { id: 'shift', permission: 'submit_reports', behindDoor: false, listedAs: null }],
    // The HR page's body: the right that page asked for, never behind the door.
    ['staff', { id: 'staff', permission: 'view_all_logs', behindDoor: false, listedAs: 'people' }],
    // «Доступи й ключі»: the access cards, on either of their two rights.
    [
        'security',
        {
            id: 'security',
            anyPermission: ['manage_accesses', 'manage_system'],
            behindDoor: true,
            listedAs: 'system',
        },
    ],
    // «ЗВ-4» (P-127): the order partner's read of the floor, behind the door
    // on `view_floor`, which only an outside partner's bundle may hold. Its
    // parts stand beside the plant's own and shut wherever those open
    // (`unless`); the bundle's narrowed list does not apply — the partner's
    // names «Замовлення» alone, and the right is the only key.
    ['floor', { id: 'floor', permission: 'view_floor', behindDoor: true, listedAs: null }],
    // «ПМ-1a»: the assistant, on its own right, never behind the door; the
    // panel also hides it while no key is mounted (`assistantShown`).
    [
        'assistant',
        { id: 'assistant', permission: 'use_assistant', behindDoor: false, listedAs: null },
    ],
]) as Record<SourceId, PanelSource>;

/** What decides whether a tab opens: the session's own answer. */
export interface PanelRights {
    permissions: readonly string[];
    /** The bundle's narrowed list («Р-16»), or null for every item. */
    allowed?: readonly string[] | null;
    /** The bundle's rank; unknown opens nothing behind a rank. */
    rank?: number | null;
}

/** Does this source open for these rights — the item's rule before the move. */
export function opensSource(id: SourceId, { permissions, allowed, rank }: PanelRights): boolean {
    const source = SOURCES[id];
    const has = (right: string) => permissions.includes(right);
    return (
        (!source.permission || has(source.permission)) &&
        (!source.anyPermission || source.anyPermission.some(has)) &&
        (!source.withoutPermission || !has(source.withoutPermission)) &&
        (!source.behindDoor || has('access_control_panel')) &&
        (source.listedAs === null || !allowed || allowed.includes(source.listedAs)) &&
        (source.minRank === undefined || (rank != null && rank >= source.minRank))
    );
}

/** Does this part open: its source, its own rights, and not its alternative. */
export function opensPart(part: TabPart, rights: PanelRights): boolean {
    return (
        opensSource(part.source, rights) &&
        (part.needs ?? []).every((right) => rights.permissions.includes(right)) &&
        (part.unless === undefined || !opensSource(part.unless, rights))
    );
}

// --- the ten sections ------------------------------------------------------

const viewProduction = ['view_production'];
/** A screen of the production panel: by «Огляд» for a reader of everyone, on its own for the rest. */
const floor = (screen: string, needs: readonly string[] = []): TabPart[] => [
    { id: 'main', source: 'main', needs: [...viewProduction, ...needs], screens: [screen] },
    { id: 'own', source: 'production', needs, screens: [screen] },
];
/** A form of `PrintPanel`: in the panel behind its door, and in the foreman's page without it. */
const printForm = (screen: string, needs: readonly string[] = []): TabPart[] => [
    { id: 'panel', source: 'print', needs, screens: [screen] },
    { id: 'foreman', source: 'shift', needs: ['print_labels', ...needs], screens: [screen] },
];
const one = (source: SourceId, screen: string): TabPart[] => [
    { id: source, source, screens: [screen] },
];

export const PANEL_SECTIONS: readonly PanelSection[] = [
    {
        id: 'sec-overview',
        path: 'overview',
        label: 'Огляд',
        icon: LayoutDashboard,
        tabs: [
            {
                key: 'today',
                skeleton: 'cards',
                label: 'Сьогодні',
                icon: Sun,
                parts: [
                    ...one('main', 'overview.today'),
                    { id: 'floor', source: 'floor', unless: 'main', screens: ['floor.today'] },
                ],
            },
            {
                key: 'hall',
                skeleton: 'cards',
                label: 'Зал',
                icon: MapIcon,
                parts: [
                    ...one('main', 'overview.hall'),
                    { id: 'floor', source: 'floor', unless: 'main', screens: ['floor.hall'] },
                ],
            },
        ],
    },
    {
        id: 'sec-shift',
        path: 'shift',
        label: 'Зміна',
        icon: ClipboardCheck,
        // R1: the foreman's page lost its own row of six. The shift is these
        // four; «Друк», «Штат», «Столи» and «Склад» left for their sections
        // (P-105b fork 4 ★).
        tabs: [
            {
                key: 'hours',
                skeleton: 'table',
                label: 'Люди і години',
                icon: Timer,
                parts: one('shift', 'shift.hours'),
            },
            {
                key: 'output',
                skeleton: 'table',
                label: 'Виробіток',
                icon: Hammer,
                parts: one('shift', 'shift.output'),
            },
            // 3d-2: the defect form out of «Виробіток»'s history modal.
            {
                key: 'defects',
                skeleton: 'form',
                label: 'Брак',
                icon: ShieldAlert,
                parts: one('shift', 'shift.defects'),
            },
            // «День» (3d-2): «Статуси бригадирів», «Зведення та вивантаження»,
            // «Закриття дня» and «Фінальне зведення» — the shift's life, draft →
            // closed → exported, for whoever closes the day: the rule of
            // «Огляд › Вивантаження й табель» they came from. The counters and
            // the roster are «Люди › Явка»'s (`people.roster`).
            {
                key: 'day',
                skeleton: 'cards',
                label: 'День',
                icon: CalendarCheck,
                parts: one('main', 'shift.day'),
            },
        ],
    },
    {
        id: 'sec-people',
        path: 'people',
        label: 'Люди',
        icon: Users,
        tabs: [
            {
                key: 'list',
                skeleton: 'table',
                label: 'Список',
                icon: Users,
                parts: [
                    {
                        id: 'panel',
                        source: 'people',
                        screens: [
                            'people.list',
                            { screen: 'people.new_worker', needs: ['register_workers'] },
                            { screen: 'people.archive', needs: ['archive_workers'] },
                        ],
                    },
                    {
                        id: 'staff',
                        source: 'staff',
                        unless: 'people',
                        screens: [
                            'people.list',
                            'people.new_worker',
                            { screen: 'people.archive', needs: ['archive_workers'] },
                        ],
                    },
                    // «До заповнення» — the one list's filter chip (3d-1), HR's worklist.
                    { id: 'todo', source: 'staff', screens: ['people.todo'] },
                    // The foreman's «Штат» — the form alone, for whoever has no list.
                    {
                        id: 'foreman',
                        source: 'shift',
                        needs: ['register_workers'],
                        screens: ['people.new_worker'],
                    },
                ],
            },
            {
                key: 'attendance',
                skeleton: 'table',
                label: 'Явка',
                icon: CalendarCheck,
                parts: [
                    // P-105b, row «Люди» (13.11.2026): «Персонал та явка» and its
                    // counters, out of «Зміна › День». The same source «День»
                    // opens by — whoever saw the roster there sees it here; HR
                    // and the group leader, who never open `main`, do not.
                    { id: 'roster', source: 'main', screens: ['people.roster'] },
                    { id: 'calendar', source: 'staff', screens: ['people.calendar'] },
                    { id: 'door', source: 'door', screens: ['people.door'] },
                ],
            },
            {
                key: 'board',
                skeleton: 'cards',
                label: 'Розподіл',
                icon: LayoutGrid,
                parts: one('personnel', 'people.board'),
            },
            {
                key: 'trainees',
                skeleton: 'table',
                label: 'Стажування',
                icon: GraduationCap,
                parts: [
                    {
                        id: 'panel',
                        source: 'people',
                        needs: ['register_workers'],
                        screens: ['people.trainees'],
                    },
                    {
                        id: 'failed',
                        source: 'people',
                        needs: ['archive_workers'],
                        screens: ['people.failed'],
                    },
                    {
                        id: 'staff',
                        source: 'staff',
                        unless: 'people',
                        needs: ['register_workers'],
                        screens: ['people.trainees'],
                    },
                ],
            },
            {
                key: 'payments',
                skeleton: 'table',
                label: 'Оплати',
                icon: Wallet,
                parts: [
                    { id: 'panel', source: 'payments', screens: ['people.payments'] },
                    {
                        id: 'staff',
                        source: 'staff',
                        needs: ['export_salary'],
                        screens: ['people.payments'],
                    },
                ],
            },
            {
                // «Ж-14» (P-239): the acts with people across people, for the
                // HR officer without the door and for every journal reader.
                // Two parts draw one screen: either right opens it.
                key: 'journal',
                skeleton: 'table',
                label: 'Журнал',
                icon: History,
                parts: [
                    {
                        id: 'people',
                        source: 'staff',
                        needs: ['view_people_logs'],
                        screens: ['people.journal'],
                    },
                    {
                        id: 'actions',
                        source: 'staff',
                        needs: ['view_action_logs'],
                        screens: ['people.journal'],
                    },
                ],
            },
            {
                // R7: the dictionary is the section's last tab.
                key: 'posts',
                skeleton: 'table',
                label: 'Посади',
                icon: Tags,
                parts: [
                    {
                        id: 'main',
                        source: 'main',
                        needs: ['manage_posts'],
                        screens: ['people.posts'],
                    },
                    {
                        id: 'staff',
                        source: 'staff',
                        needs: ['manage_posts'],
                        screens: ['people.posts'],
                    },
                ],
            },
        ],
    },
    {
        id: 'sec-production',
        path: 'production',
        label: 'Виробництво',
        icon: Factory,
        tabs: [
            {
                key: 'flow',
                skeleton: 'cards',
                label: 'Потік',
                icon: ScanLine,
                parts: floor('production.flow'),
            },
            {
                key: 'output',
                skeleton: 'table',
                label: 'Виробіток',
                icon: Hammer,
                parts: floor('production.output'),
            },
            {
                key: 'orders',
                skeleton: 'table',
                label: 'Замовлення',
                icon: ClipboardList,
                parts: one('orders', 'production.orders'),
            },
            {
                key: 'shipments',
                skeleton: 'table',
                label: 'Відвантаження',
                icon: Truck,
                parts: one('orders', 'production.shipments'),
            },
            {
                key: 'reconcile',
                skeleton: 'table',
                label: 'Звірка',
                icon: GitCompare,
                parts: floor('production.reconcile'),
            },
            {
                key: 'charts',
                skeleton: 'cards',
                label: 'Графіки',
                icon: LineChart,
                parts: [
                    // «Динаміка по фазах», the chart «Огляд › Виробництво» opened with.
                    {
                        id: 'main',
                        source: 'main',
                        screens: [
                            'production.phases',
                            { screen: 'production.charts', needs: viewProduction },
                        ],
                    },
                    { id: 'own', source: 'production', screens: ['production.charts'] },
                ],
            },
            {
                key: 'tables',
                skeleton: 'cards',
                label: 'Столи',
                icon: Table2,
                parts: [
                    ...floor('production.tables', ['manage_production']),
                    // The foreman's «Столи»: the same control, from the aisle.
                    {
                        id: 'foreman',
                        source: 'shift',
                        needs: ['manage_production'],
                        screens: ['production.tables'],
                    },
                ],
            },
        ],
    },
    {
        id: 'sec-print',
        path: 'print',
        label: 'Друк',
        icon: Printer,
        tabs: [
            {
                key: 'workers',
                skeleton: 'form',
                label: 'Працівники',
                icon: UserRound,
                parts: printForm('print.workers'),
            },
            {
                key: 'trainees',
                skeleton: 'form',
                label: 'Стажери',
                icon: GraduationCap,
                parts: printForm('print.trainees', ['print_trainee_labels']),
            },
            {
                key: 'batteries',
                skeleton: 'form',
                label: 'Батареї',
                icon: BatteryCharging,
                parts: printForm('print.batteries'),
            },
            {
                key: 'boxes',
                skeleton: 'form',
                label: 'Коробки',
                icon: Package,
                parts: printForm('print.boxes'),
            },
            {
                // «ДР-2» (P-166): the day's unit runs, a state each; «ДР-4»
                // gives the opened run its actions.
                key: 'runs',
                skeleton: 'table',
                label: 'Запуски друку',
                icon: ListOrdered,
                parts: printForm('print.runs', ['manage_production']),
            },
        ],
    },
    {
        id: 'sec-catalog',
        path: 'catalog',
        label: 'Каталог',
        icon: LibraryBig,
        tabs: [
            {
                key: 'batteries',
                skeleton: 'table',
                label: 'Батареї',
                icon: BatteryCharging,
                parts: one('batteries', 'catalog.batteries'),
            },
            {
                key: 'cells',
                skeleton: 'table',
                label: 'Елементи',
                icon: Cpu,
                parts: one('batteries', 'catalog.cells'),
            },
            {
                key: 'colors',
                skeleton: 'cards',
                label: 'Кольори',
                icon: Palette,
                parts: one('batteries', 'catalog.colors'),
            },
            {
                key: 'instructions',
                skeleton: 'table',
                label: 'Інструкції',
                icon: BookOpen,
                parts: one('instructions', 'catalog.instructions'),
            },
            {
                key: 'parts',
                skeleton: 'table',
                label: 'Назви деталей',
                icon: Puzzle,
                parts: one('system', 'catalog.part_names'),
            },
            {
                key: 'import',
                skeleton: 'form',
                label: 'Імпорт',
                icon: FileSpreadsheet,
                parts: one('batteries', 'catalog.import'),
            },
        ],
    },
    {
        id: 'sec-quality',
        path: 'quality',
        label: 'Якість',
        icon: ShieldCheck,
        tabs: [
            {
                key: 'figures',
                skeleton: 'cards',
                label: 'Показники',
                icon: Gauge,
                parts: one('quality', 'quality.figures'),
            },
            {
                key: 'settings',
                skeleton: 'form',
                label: 'Налаштування',
                icon: SlidersHorizontal,
                parts: one('quality', 'quality.settings'),
            },
        ],
    },
    {
        id: 'sec-warehouse',
        path: 'warehouse',
        label: 'Склад',
        icon: Warehouse,
        tabs: [
            {
                key: 'stock',
                skeleton: 'table',
                label: 'Залишки',
                icon: Package,
                parts: [
                    ...one('warehouse', 'warehouse.stock'),
                    {
                        id: 'floor',
                        source: 'floor',
                        unless: 'warehouse',
                        screens: ['floor.stock'],
                    },
                ],
            },
            {
                key: 'moves',
                skeleton: 'table',
                label: 'Рухи',
                icon: Truck,
                parts: [
                    { id: 'panel', source: 'warehouse', screens: ['warehouse.moves'] },
                    // The foreman's «Взяв / Повернув / Мої рухи»: «Рухи» of his own.
                    { id: 'own', source: 'shift', screens: ['warehouse.own'] },
                ],
            },
            {
                key: 'places',
                skeleton: 'table',
                label: 'Склади',
                icon: Warehouse,
                parts: one('warehouse', 'warehouse.places'),
            },
            {
                key: 'auto',
                skeleton: 'form',
                label: 'Авто-списання',
                icon: Archive,
                parts: one('warehouse', 'warehouse.auto'),
            },
        ],
    },
    {
        id: 'sec-system',
        path: 'system',
        label: 'Система',
        icon: Settings,
        tabs: [
            {
                key: 'state',
                skeleton: 'cards',
                label: 'Стан',
                icon: Gauge,
                parts: one('system', 'system.state'),
            },
            {
                key: 'workday',
                skeleton: 'form',
                label: 'Робочий день',
                icon: Timer,
                parts: one('system', 'system.workday'),
            },
            {
                key: 'devices',
                skeleton: 'table',
                label: 'Пристрої',
                icon: Computer,
                parts: [
                    { id: 'devices', source: 'devices', screens: ['system.devices'] },
                    // «Пароль планшетів».
                    { id: 'kiosk', source: 'system', screens: ['system.kiosk'] },
                ],
            },
            {
                key: 'printers',
                skeleton: 'cards',
                label: 'Принтери',
                icon: Printer,
                parts: [
                    { id: 'printers', source: 'printers', screens: ['system.printers'] },
                    // The print matrix, out of «Огляд».
                    { id: 'matrix', source: 'main', screens: ['system.print_matrix'] },
                ],
            },
            {
                key: 'sound',
                skeleton: 'cards',
                label: 'Звук',
                icon: Headphones,
                parts: one('audio', 'system.sound'),
            },
            {
                key: 'changes',
                skeleton: 'table',
                label: 'Нововведення',
                icon: History,
                parts: one('changes', 'system.changes'),
            },
        ],
    },
    {
        id: 'sec-security',
        path: 'security',
        label: 'Безпека',
        icon: LockKeyhole,
        tabs: [
            {
                key: 'access',
                skeleton: 'table',
                label: 'Доступи й ключі',
                icon: KeyRound,
                parts: one('security', 'security.access'),
            },
            {
                key: 'journal',
                skeleton: 'table',
                label: 'Журнал',
                icon: ShieldCheck,
                parts: one('audit', 'security.journal'),
            },
        ],
    },
    {
        // «ПМ-1a»: one tab, the chat; last, after everything it explains.
        id: 'sec-assistant',
        path: 'assistant',
        label: 'Асистент',
        icon: MessageSquare,
        tabs: [
            {
                key: 'chat',
                skeleton: 'cards',
                label: 'Розмови',
                icon: MessageSquare,
                parts: one('assistant', 'assistant.chat'),
            },
        ],
    },
];

/** The sections this session opens, each with only its open tabs and their open parts. */
export function openSections(rights: PanelRights): OpenSection[] {
    return PANEL_SECTIONS.map((section) => ({
        ...section,
        tabs: section.tabs
            .map((tab) => ({
                ...tab,
                open: tab.parts.filter((part) => opensPart(part, rights)).map((part) => part.id),
            }))
            .filter((tab) => tab.open.length > 0),
    })).filter((section) => section.tabs.length > 0);
}

/** The tab's address in the panel. */
export function tabPath(section: string, tab: string): string {
    return `/panel/${section}/${tab}`;
}

/**
 * Where each item of the eight-section panel lives now: the address its old
 * links, the search, the board's «Відкрити картку» and the bundle's list all
 * lead to.
 */
export const SOURCE_HOME: Readonly<Record<SourceId, readonly [string, string]>> = {
    main: ['overview', 'today'],
    changes: ['system', 'changes'],
    audit: ['security', 'journal'],
    shift: ['shift', 'hours'],
    people: ['people', 'list'],
    personnel: ['people', 'board'],
    payments: ['people', 'payments'],
    staff: ['people', 'list'],
    production: ['production', 'flow'],
    batteries: ['catalog', 'batteries'],
    orders: ['production', 'orders'],
    print: ['print', 'workers'],
    instructions: ['catalog', 'instructions'],
    quality: ['quality', 'figures'],
    warehouse: ['warehouse', 'stock'],
    system: ['system', 'state'],
    printers: ['system', 'printers'],
    audio: ['system', 'sound'],
    devices: ['system', 'devices'],
    door: ['people', 'attendance'],
    security: ['security', 'access'],
    floor: ['overview', 'today'],
    assistant: ['assistant', 'chat'],
};

/** The address an item of the eight-section panel leads to now. */
export function sourcePath(id: SourceId): string {
    const [section, tab] = SOURCE_HOME[id];
    return tabPath(section, tab);
}

/**
 * The addresses of the eight-section panel, `<section>/<item>`, and where each
 * leads now. One release, then row «Р-27c» deletes them.
 */
export const LEGACY_ADDRESSES: Readonly<Record<string, SourceId>> = {
    'overview/main': 'main',
    'overview/changes': 'changes',
    'overview/audit': 'audit',
    'shift/shift': 'shift',
    'people/people': 'people',
    'people/personnel': 'personnel',
    'people/payments': 'payments',
    'people/staff': 'staff',
    'production/production': 'production',
    'production/batteries': 'batteries',
    'production/orders': 'orders',
    'production/print': 'print',
    'production/instructions': 'instructions',
    'quality/quality': 'quality',
    'warehouse/warehouse': 'warehouse',
    'system/system': 'system',
    'system/printers': 'printers',
    'system/audio': 'audio',
    'system/devices': 'devices',
    'security/door': 'door',
    'security/security': 'security',
};

function findTab(section: string, tab: string): [PanelSection, PanelTab] | null {
    const s = PANEL_SECTIONS.find((entry) => entry.path === section);
    const t = s?.tabs.find((entry) => entry.key === tab);
    return s && t ? [s, t] : null;
}

/** «Section › Tab» — a section left with one tab is named by the tab alone elsewhere (R6). */
function placeLabel(section: string, tab: string): string {
    const found = findTab(section, tab);
    return found ? `${found[0].label} › ${found[1].label}` : 'Панель';
}

/** Where an item of the eight-section panel lives now, in words: «Люди › Список». */
export function sectionLabel(id: SourceId): string {
    const [section, tab] = SOURCE_HOME[id];
    return placeLabel(section, tab);
}

/**
 * What `access_control_panel` would open for these rights («Л-2d», fix 5), in
 * the panel's order: a section whose every tab opens by its name alone, any
 * other tab as «Section › Tab».
 *
 * The dossier's «Відкриває панель керування» row asks it before the tick is
 * set, so the door is assumed open; only parts behind the door are the door's
 * to name — the foreman's and the HR page's never stood behind it. `allowed`
 * is the bundle's own list, `rank` the person's step: without it a tab behind
 * a rank is left out.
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
    return PANEL_SECTIONS.flatMap((section) => {
        const opened = section.tabs.filter((tab) =>
            tab.parts.some((part) => SOURCES[part.source].behindDoor && opensPart(part, rights)),
        );
        if (opened.length === section.tabs.length) return [section.label];
        return opened.map((tab) => `${section.label} › ${tab.label}`);
    });
}
