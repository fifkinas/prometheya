import { describe, expect, it } from 'vitest';

import { NAV, opensSection, type TabId } from '@/features/control-panel/nav';

import { PANEL_SECTIONS, openSections, opensPart, type PanelRights } from './sections';

/**
 * R8 («Р-27d», P-105b): rights parity is proven, not promised.
 *
 * BEFORE is the eight-section panel as it stood on 13.11.2026 (b61c0a2c),
 * written out here and NOT read from `sections.ts`: each of its twenty-one
 * items with the rule that opened it (the seventeen read from `nav.ts`, which
 * did not change, behind the door) and the screens inside it, each with the
 * rights its inner tab or block asked for. AFTER is the registry. For every
 * shape of today the two must name the same set of screens — every screen a
 * shape opened it still opens, and nothing else opens.
 *
 * A screen is a thing a person sees, by its component; one thing that stood
 * in two places (P-105a's «dup» marks) is one screen.
 */

type Screen = string;
type Use = readonly [Screen, ...string[]];

/** The screens inside each item before the move, with the rights each asked for. */
const BEFORE: Record<
    TabId | 'shift' | 'staff' | 'security' | 'floor' | 'assistant',
    readonly Use[]
> = {
    // The old director page, six tabs (`MainTab`).
    main: [
        ['overview.today'],
        ['overview.hall'],
        ['shift.day'],
        // The counters and «Персонал та явка» stood inside `shift.day` on
        // b61c0a2c; only their address changed when they moved to
        // «Люди › Явка» (13.11.2026): the same item, the same rule, opens them.
        ['people.roster'],
        ['production.phases'],
        ['production.flow', 'view_production'],
        ['production.output', 'view_production'],
        ['production.reconcile', 'view_production'],
        ['production.charts', 'view_production'],
        ['production.tables', 'view_production', 'manage_production'],
        ['people.posts', 'manage_posts'],
        ['system.print_matrix'],
    ],
    changes: [['system.changes']],
    audit: [['security.journal']],
    // The foreman's page, six tabs (`ForemanDashboard`'s TABS and their `need`).
    shift: [
        ['shift.hours'],
        ['shift.output'],
        // The defect form inside «Виробіток»'s history modal (its own tab
        // «Брак» since 3d-2): one screen of the same page, the same right.
        ['shift.defects'],
        ['print.workers', 'print_labels'],
        ['print.trainees', 'print_labels', 'print_trainee_labels'],
        ['print.batteries', 'print_labels'],
        ['print.boxes', 'print_labels'],
        // Born after the move («ДР-2», 27.11.2026): «Запуски друку» stands
        // beside the print forms for whoever may also manage production.
        ['print.runs', 'print_labels', 'manage_production'],
        ['people.new_worker', 'register_workers'],
        ['production.tables', 'manage_production'],
        ['warehouse.own'],
    ],
    // `PeopleTab`'s five.
    people: [
        ['people.list'],
        ['people.new_worker', 'register_workers'],
        ['people.trainees', 'register_workers'],
        ['people.archive', 'archive_workers'],
        ['people.failed', 'archive_workers'],
    ],
    personnel: [['people.board']],
    payments: [['people.payments']],
    // The HR page's body, five tabs; «Список» carried the form, the trainee
    // panels and «Архів».
    staff: [
        ['people.calendar'],
        ['people.list'],
        ['people.new_worker'],
        ['people.trainees', 'register_workers'],
        ['people.archive', 'archive_workers'],
        ['people.todo'],
        ['people.posts', 'manage_posts'],
        ['people.payments', 'export_salary'],
        // Born after the move («Ж-14», 18.12.2026): «Журнал» of the acts with
        // people, on either journal right; one screen, so either line adds it.
        ['people.journal', 'view_people_logs'],
        ['people.journal', 'view_action_logs'],
    ],
    production: [
        ['production.flow'],
        ['production.output'],
        ['production.reconcile'],
        ['production.charts'],
        ['production.tables', 'manage_production'],
    ],
    batteries: [['catalog.batteries'], ['catalog.colors'], ['catalog.cells'], ['catalog.import']],
    // «Відвантаження» was born after the move («ЗВ-10», 14.12.2026), on the same right.
    orders: [['production.orders'], ['production.shipments']],
    // `PrintPanel`: «Стажери» by print_trainee_labels.
    print: [
        ['print.workers'],
        ['print.trainees', 'print_trainee_labels'],
        ['print.batteries'],
        ['print.boxes'],
        // Born after the move («ДР-2»), as in `shift` above.
        ['print.runs', 'manage_production'],
    ],
    instructions: [['catalog.instructions']],
    // `QualityTab`: the figures; the thresholds and the reasons dictionary (R7).
    quality: [['quality.figures'], ['quality.settings']],
    warehouse: [['warehouse.stock'], ['warehouse.moves'], ['warehouse.places'], ['warehouse.auto']],
    // `SystemTab`'s eight cards.
    system: [['system.state'], ['system.workday'], ['system.kiosk'], ['catalog.part_names']],
    printers: [['system.printers']],
    audio: [['system.sound']],
    devices: [['system.devices']],
    door: [['people.door']],
    security: [['security.access']],
    // Born after the move («ЗВ-4», P-127): the order partner's read of the
    // floor — three read-only screens of its own, never the plant's.
    floor: [['floor.today'], ['floor.hall'], ['floor.stock']],
    // Born after the move («ПМ-1a», 10.12.2026): the assistant, on its own right.
    assistant: [['assistant.chat']],
};

/** Did this item open before the move — the rule as `sections.ts` held it on b61c0a2c. */
function openedBefore(id: keyof typeof BEFORE, r: PanelRights): boolean {
    const has = (right: string) => r.permissions.includes(right);
    const listed = (key: string) => !r.allowed || r.allowed.includes(key);
    switch (id) {
        case 'shift':
            return has('submit_reports');
        case 'assistant':
            return has('use_assistant');
        case 'staff':
            return has('view_all_logs') && listed('people');
        case 'security':
            return (
                has('access_control_panel') &&
                (has('manage_accesses') || has('manage_system')) &&
                listed('system')
            );
        case 'floor':
            // The right alone behind the door; a bundle's narrowed list never shut it.
            return has('access_control_panel') && has('view_floor');
        default: {
            const item = NAV.find((entry) => entry.id === id);
            if (!item) throw new Error(id);
            return (
                has('access_control_panel') &&
                opensSection(item, r.permissions, r.allowed ?? null, r.rank ?? undefined)
            );
        }
    }
}

function screensBefore(r: PanelRights): Screen[] {
    const out = new Set<Screen>();
    for (const id of Object.keys(BEFORE) as (keyof typeof BEFORE)[]) {
        if (!openedBefore(id, r)) continue;
        for (const [screen, ...needs] of BEFORE[id]) {
            if (needs.every((right) => r.permissions.includes(right))) out.add(screen);
        }
    }
    return [...out].sort();
}

function screensAfter(r: PanelRights): Screen[] {
    const out = new Set<Screen>();
    for (const section of openSections(r)) {
        for (const tab of section.tabs) {
            for (const part of tab.parts) {
                if (!opensPart(part, r)) continue;
                for (const use of part.screens) {
                    const { screen, needs = [] } = typeof use === 'string' ? { screen: use } : use;
                    if (needs.every((right) => r.permissions.includes(right))) out.add(screen);
                }
            }
        }
    }
    return [...out].sort();
}

/** «Section › tab, tab» lines, the shape as the sidebar and the tab rows draw it. */
const drawn = (r: PanelRights) =>
    openSections(r).map((s) => `${s.label}: ${s.tabs.map((t) => t.label).join(', ')}`);

// The bundles as `Backend/core/role_registry.py` ships them (BUILTIN_ROLES),
// and the plant's posts as the walk of 12.11.2026 read them (P-105a §2).
const FULL = [
    'print_labels',
    'print_trainee_labels',
    'view_own_logs',
    'view_all_logs',
    'override_attendance',
    'download_excel',
    'export_salary',
    'register_workers',
    'delete_workers',
    'archive_workers',
    'submit_reports',
    'view_warehouse',
    'manage_warehouse',
    'manage_orders',
    'approve_orders',
    'manage_posts',
    'assign_roles',
    'manage_system',
    'access_control_panel',
    'print_for_others',
    'view_production',
    'manage_production',
    'correct_production',
    'correct_exported_day',
    'view_as_other',
    'erase_labels',
    'assign_trade_posts',
    'manage_printers',
    'view_action_logs',
    'manage_devices',
    'lead_everyone',
    'lead_outside_trades',
    'manage_accesses',
];

const SHAPES: Record<string, PanelRights> = {
    programmer: {
        permissions: [...FULL, 'delete_action_logs', 'assign_external_posts'],
        allowed: null,
        rank: 6,
    },
    director: { permissions: FULL, allowed: null, rank: 6 },
    // shift_lead: everything but the accesses register.
    'shift lead': {
        permissions: FULL.filter((right) => right !== 'manage_accesses'),
        allowed: null,
        rank: 5,
    },
    HR: {
        permissions: [
            'view_own_logs',
            'view_all_logs',
            'override_attendance',
            'download_excel',
            'export_salary',
            'register_workers',
            'archive_workers',
            'manage_posts',
            'assign_roles',
            'lead_everyone',
            // «Ж-14»: the journal of acts with people.
            'view_people_logs',
        ],
        allowed: null,
        rank: 4,
    },
    // post_12: the foreman's bundle at rank 4, no door.
    'group leader': {
        permissions: [
            'print_labels',
            'print_trainee_labels',
            'view_own_logs',
            'view_all_logs',
            'download_excel',
            'register_workers',
            'delete_workers',
            'archive_workers',
            'submit_reports',
            'view_warehouse',
            'print_for_others',
            'view_production',
            'manage_production',
            'correct_production',
            'lead_everyone',
        ],
        allowed: null,
        rank: 4,
    },
    // post_10 / post_11: «Старший», the door narrowed to «Виробництво».
    senior: {
        permissions: [
            'print_labels',
            'print_trainee_labels',
            'view_own_logs',
            'submit_reports',
            'print_for_others',
            'access_control_panel',
            'view_production',
            'correct_production',
        ],
        allowed: ['production'],
        rank: 1,
    },
    // 129 people: print_labels and their own logs, never the panel.
    worker: { permissions: ['print_labels', 'view_own_logs'], allowed: null, rank: 0 },
    // post_32, empty today: the partner's one section.
    'order manager': {
        permissions: ['access_control_panel', 'manage_orders', 'view_own_logs'],
        allowed: ['orders'],
        rank: 2,
    },
    // «ЗВ-4»: the same bundle once the programmer has ticked «Бачить цех наживо».
    'order manager with the floor': {
        permissions: ['access_control_panel', 'manage_orders', 'view_own_logs', 'view_floor'],
        allowed: ['orders'],
        rank: 2,
    },
    // Two more shapes the rules have to survive: a foreman holding the door
    // and a storekeeper's narrowed bundle.
    'foreman with the door': {
        permissions: [
            'submit_reports',
            'print_labels',
            'register_workers',
            'view_all_logs',
            'access_control_panel',
        ],
        allowed: null,
        rank: 3,
    },
    storekeeper: {
        permissions: ['access_control_panel', 'view_warehouse', 'view_all_logs'],
        allowed: ['warehouse'],
        rank: 4,
    },
};

describe('R8: every shape opens after the move exactly what it opened before', () => {
    for (const [name, rights] of Object.entries(SHAPES)) {
        it(`${name}: the same screens, nothing more, nothing less`, () => {
            expect(screensAfter(rights)).toEqual(screensBefore(rights));
        });
    }

    it('gives the director, the shift lead and the programmer all ten sections', () => {
        for (const name of ['director', 'shift lead', 'programmer']) {
            expect(openSections(SHAPES[name]!).map((s) => s.label)).toEqual([
                'Огляд',
                'Зміна',
                'Люди',
                'Виробництво',
                'Друк',
                'Каталог',
                'Якість',
                'Склад',
                'Система',
                'Безпека',
            ]);
        }
    });

    it('draws the senior his shift, the floor, printing and his own warehouse moves', () => {
        expect(drawn(SHAPES.senior!)).toEqual([
            'Зміна: Люди і години, Виробіток, Брак',
            'Виробництво: Потік, Виробіток, Звірка, Графіки',
            'Друк: Працівники, Стажери, Батареї, Коробки',
            'Склад: Рухи',
        ]);
    });

    it('draws HR «Люди» alone, six tabs, without the door', () => {
        expect(drawn(SHAPES.HR!)).toEqual([
            'Люди: Список, Явка, Стажування, Оплати, Журнал, Посади',
        ]);
    });

    it('keeps the group leader’s foreman tabs: printing, «Столи» and his moves', () => {
        expect(drawn(SHAPES['group leader']!)).toEqual([
            'Зміна: Люди і години, Виробіток, Брак',
            'Люди: Список, Явка, Стажування',
            'Виробництво: Столи',
            'Друк: Працівники, Стажери, Батареї, Коробки, Запуски друку',
            'Склад: Рухи',
        ]);
    });

    it('opens nothing for a worker, and the two tabs of the orders for the order manager', () => {
        expect(openSections(SHAPES.worker!)).toEqual([]);
        expect(drawn(SHAPES['order manager']!)).toEqual(['Виробництво: Замовлення, Відвантаження']);
    });
});

describe('«ЗВ-4»: the partner reads the floor in three read-only parts, no eleventh section', () => {
    it('mounts «Сьогодні», «Зал» and «Залишки» for the partner with view_floor', () => {
        expect(drawn(SHAPES['order manager with the floor']!)).toEqual([
            'Огляд: Сьогодні, Зал',
            'Виробництво: Замовлення, Відвантаження',
            'Склад: Залишки',
        ]);
        expect(screensAfter(SHAPES['order manager with the floor']!)).toEqual([
            'floor.hall',
            'floor.stock',
            'floor.today',
            'production.orders',
            'production.shipments',
        ]);
        // The floor adds no section of its own; the eleventh is «Асистент» («ПМ-1a»).
        expect(PANEL_SECTIONS).toHaveLength(11);
        expect(PANEL_SECTIONS.map((section) => section.id)).not.toContain('sec-floor');
    });

    it('shuts each part wherever the plant’s own part opens (`unless`)', () => {
        for (const name of ['director', 'shift lead', 'programmer', 'storekeeper']) {
            const rights = SHAPES[name]!;
            const withRight = { ...rights, permissions: [...rights.permissions, 'view_floor'] };
            expect(screensAfter(withRight).filter((s) => s.startsWith('floor.'))).toEqual(
                name === 'storekeeper' ? ['floor.hall', 'floor.today'] : [],
            );
        }
    });

    it('opens nothing of the floor without the door', () => {
        const rights = { permissions: ['view_floor'], allowed: null, rank: 2 };
        expect(screensAfter(rights)).toEqual([]);
    });
});

describe('«Зміна» after 3d-2: three tabs for the shift, «День» for whoever closes the day', () => {
    const shift = (rights: PanelRights) =>
        openSections(rights)
            .find((s) => s.path === 'shift')
            ?.tabs.map((t) => t.key);

    it('gives a senior and a group leader the shift’s three tabs and no «День»', () => {
        expect(shift(SHAPES.senior!)).toEqual(['hours', 'output', 'defects']);
        expect(shift(SHAPES['group leader']!)).toEqual(['hours', 'output', 'defects']);
    });

    it('gives the director, the shift lead and the programmer all four', () => {
        for (const name of ['director', 'shift lead', 'programmer']) {
            expect(shift(SHAPES[name]!)).toEqual(['hours', 'output', 'defects', 'day']);
        }
    });

    it('opens «День» by the rule «Вивантаження й табель» had, never by the shift report', () => {
        expect(shift({ permissions: ['view_all_logs', 'access_control_panel'] })).toEqual(['day']);
        expect(shift({ permissions: ['submit_reports'] })).toEqual(['hours', 'output', 'defects']);
        expect(shift({ permissions: ['view_all_logs'] })).toBeUndefined();
    });

    it('keeps «Друк», «Штат», «Столи» and «Склад» out of «Зміна» (fork 4 ★)', () => {
        const labels = PANEL_SECTIONS.find((s) => s.path === 'shift')?.tabs.map((t) => t.label);
        expect(labels).toEqual(['Люди і години', 'Виробіток', 'Брак', 'День']);
    });
});

describe('the trap R8 exists for: «Друк»', () => {
    it('stays shut on print_labels alone — 129 workers hold it', () => {
        const sections = openSections({ permissions: ['print_labels'], rank: 0 });
        expect(sections.some((s) => s.path === 'print')).toBe(false);
    });

    it('opens on print_labels behind the door, or with the shift report', () => {
        const behindDoor = openSections({
            permissions: ['print_labels', 'access_control_panel'],
        });
        const foreman = openSections({ permissions: ['print_labels', 'submit_reports'] });
        expect(behindDoor.some((s) => s.path === 'print')).toBe(true);
        expect(foreman.some((s) => s.path === 'print')).toBe(true);
    });

    it('needs print_labels either way: the door or the shift without it opens no form', () => {
        const sections = openSections({
            permissions: ['access_control_panel', 'submit_reports'],
        });
        expect(sections.some((s) => s.path === 'print')).toBe(false);
    });
});

describe('what the HR page carried without the door', () => {
    const noDoor = (extra: string[]) =>
        openSections({ permissions: ['view_all_logs', ...extra], rank: 4 }).find(
            (s) => s.path === 'people',
        );

    it('opens «Список» and «Явка» on view_all_logs alone', () => {
        expect(noDoor([])?.tabs.map((t) => t.key)).toEqual(['list', 'attendance']);
    });

    it('opens «Посади» on manage_posts and «Оплати» on export_salary', () => {
        expect(noDoor(['manage_posts'])?.tabs.map((t) => t.key)).toContain('posts');
        expect(noDoor(['export_salary'])?.tabs.map((t) => t.key)).toContain('payments');
        expect(noDoor([])?.tabs.map((t) => t.key)).not.toContain('payments');
    });

    it('opens «Журнал» on either journal right beside view_all_logs («Ж-14»)', () => {
        expect(noDoor(['view_people_logs'])?.tabs.find((t) => t.key === 'journal')?.open).toEqual([
            'people',
        ]);
        expect(noDoor(['view_action_logs'])?.tabs.find((t) => t.key === 'journal')?.open).toEqual([
            'actions',
        ]);
        expect(noDoor([])?.tabs.map((t) => t.key)).not.toContain('journal');
        // Without view_all_logs neither right opens it: the server asks for both.
        const people = openSections({ permissions: ['view_people_logs'], rank: 4 }).find(
            (s) => s.path === 'people',
        );
        expect(people).toBeUndefined();
    });

    it('never opens «Розподіл» or «Прохідна» without the door', () => {
        const people = openSections({ permissions: ['view_all_logs'], rank: 6 }).find(
            (s) => s.path === 'people',
        );
        expect(people?.tabs.map((t) => t.key)).not.toContain('board');
        expect(people?.tabs.find((t) => t.key === 'attendance')?.open).toEqual(['calendar']);
    });
});
