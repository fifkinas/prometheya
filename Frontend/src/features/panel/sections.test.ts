import { describe, expect, it } from 'vitest';

import { NAV } from '@/features/control-panel/nav';

import {
    PANEL_ITEMS,
    PANEL_SECTIONS,
    itemPath,
    openSections,
    sectionLabel,
    sectionsFor,
    type PanelRights,
} from './sections';

/** The open sections as «Section: item, item» lines, in the panel's order. */
const shape = (rights: PanelRights) =>
    openSections(rights).map(
        (section) => `${section.label}: ${section.items.map((item) => item.label).join(', ')}`,
    );

/** The open items' ids, flat. */
const ids = (rights: PanelRights) =>
    openSections(rights).flatMap((section) => section.items.map((item) => item.id));

const DIRECTOR = [
    'access_control_panel',
    'view_all_logs',
    'view_production',
    'correct_production',
    'manage_production',
    'view_warehouse',
    'manage_warehouse',
    'manage_orders',
    'export_salary',
    'print_labels',
    'manage_system',
    'manage_printers',
    'manage_devices',
    'manage_accesses',
    'view_action_logs',
    'submit_reports',
    'register_workers',
];

const FOREMAN = ['submit_reports', 'print_labels', 'register_workers', 'view_all_logs'];

describe('the registry («Р-27», pass 3)', () => {
    it('keeps every one of the seventeen control-panel ids, unchanged, exactly once', () => {
        const listed = PANEL_ITEMS.map((item) => item.id);
        for (const { id } of NAV) {
            expect(listed.filter((entry) => entry === id)).toHaveLength(1);
        }
        expect(listed).toHaveLength(NAV.length + 3);
    });

    it('gives sections ids no item uses, so the tab ids never collide', () => {
        const items = new Set<string>(PANEL_ITEMS.map((item) => item.id));
        for (const section of PANEL_SECTIONS) expect(items.has(section.id)).toBe(false);
    });

    it('addresses an item under its section', () => {
        expect(itemPath('orders')).toBe('/panel/production/orders');
        expect(itemPath('staff')).toBe('/panel/people/staff');
        expect(itemPath('security')).toBe('/panel/security/security');
    });
});

describe('openSections', () => {
    it('gives the director all eight sections in the order of S8', () => {
        expect(
            openSections({ permissions: DIRECTOR, allowed: null, rank: 6 }).map((s) => s.label),
        ).toEqual([
            'Огляд',
            'Зміна',
            'Люди',
            'Виробництво',
            'Якість',
            'Склад',
            'Система',
            'Безпека',
        ]);
    });

    it('gives a foreman without the panel right «Зміна», «Штат» and nothing of the seventeen', () => {
        const open = ids({ permissions: FOREMAN, allowed: null, rank: 3 });
        expect(open).toEqual(['shift', 'staff']);
        expect(open.some((id) => NAV.some((item) => item.id === id))).toBe(false);
    });

    it('adds «Огляд», «Якість», «Батареї» and «Люди» once the same foreman holds the door', () => {
        const rights = {
            permissions: [...FOREMAN, 'access_control_panel'],
            allowed: null,
            rank: 3,
        };
        expect(shape(rights)).toEqual([
            'Огляд: Огляд',
            'Зміна: Зміна',
            'Люди: Люди, Штат',
            'Виробництво: Батареї, Друк',
            'Якість: Якість',
        ]);
    });

    it('gives the partner from Dnipro «Виробництво › Замовлення» alone', () => {
        const rights = {
            permissions: ['access_control_panel', 'manage_orders'],
            allowed: ['orders'],
            rank: 1,
        };
        expect(shape(rights)).toEqual(['Виробництво: Замовлення']);
    });

    it('narrows to the bundle’s list: a list of «Склад» opens «Склад» only', () => {
        const rights = {
            permissions: ['access_control_panel', 'view_warehouse', 'view_all_logs'],
            allowed: ['warehouse'],
            rank: 4,
        };
        expect(shape(rights)).toEqual(['Склад: Склад']);
    });

    it('never widens past the rights: a listed item without its right stays shut', () => {
        const rights = {
            permissions: ['access_control_panel', 'view_all_logs'],
            allowed: ['main', 'printers'],
            rank: 4,
        };
        expect(ids(rights)).toEqual(['main']);
    });

    it('opens «Доступи й ключі» on either of its two rights, behind the door', () => {
        expect(ids({ permissions: ['access_control_panel', 'manage_accesses'] })).toEqual([
            'security',
        ]);
        expect(ids({ permissions: ['manage_accesses', 'manage_system'] })).toEqual([]);
    });

    it('opens nothing for the panel right alone below the ranks that open items', () => {
        expect(openSections({ permissions: ['access_control_panel'], rank: 4 })).toEqual([]);
    });
});

describe('sectionLabel', () => {
    it('names an item by its section, or bare when the two share the name', () => {
        expect(sectionLabel('orders')).toBe('Виробництво › Замовлення');
        expect(sectionLabel('warehouse')).toBe('Склад');
        expect(sectionLabel('audit')).toBe('Огляд › Журнал');
    });
});

describe('sectionsFor', () => {
    it('names the partner’s one item as «Виробництво › Замовлення»', () => {
        expect(sectionsFor(['manage_orders'], ['orders'])).toEqual(['Виробництво › Замовлення']);
    });

    it('names every item the rights open when the bundle is not narrowed', () => {
        expect(sectionsFor(['manage_printers', 'view_action_logs'])).toEqual([
            'Огляд › Журнал',
            'Система › Принтери',
        ]);
        expect(sectionsFor(['manage_printers', 'view_action_logs'], null)).toEqual([
            'Огляд › Журнал',
            'Система › Принтери',
        ]);
    });

    it('names the overlap of the rights and the bundle’s list, never more', () => {
        expect(
            sectionsFor(['view_all_logs', 'manage_printers'], ['main', 'printers', 'audit']),
        ).toEqual(['Огляд', 'Система › Принтери']);
    });

    it('never names «Зміна» or «Штат»: they were never behind the door', () => {
        expect(sectionsFor(['submit_reports', 'view_all_logs'])).not.toContain('Зміна');
        expect(sectionsFor(['submit_reports', 'view_all_logs'])).not.toContain('Люди › Штат');
    });

    it('leaves «Розподіл» out without a rank and below 5, and lists it from 5', () => {
        const rights = ['view_all_logs'];
        expect(sectionsFor(rights)).not.toContain('Люди › Розподіл');
        expect(sectionsFor(rights, null, 4)).not.toContain('Люди › Розподіл');
        expect(sectionsFor(rights, null, 6)).toEqual([
            'Огляд',
            // «Ю»: rank 6 opens «Нововведення» as well.
            'Огляд › Нововведення',
            'Люди',
            'Люди › Розподіл',
            'Виробництво › Батареї',
            'Якість',
            'Безпека › Прохідна',
        ]);
        expect(sectionsFor(rights, null, 5)).not.toContain('Огляд › Нововведення');
    });

    it('needs rank 5 and view_all_logs, both, for «Прохідна» («ХК-6»)', () => {
        expect(sectionsFor(['view_all_logs'], null, 4)).not.toContain('Безпека › Прохідна');
        expect(sectionsFor([], null, 6)).not.toContain('Безпека › Прохідна');
        expect(sectionsFor(['view_all_logs'], null, 5)).toContain('Безпека › Прохідна');
    });
});

/** The per-right rules the control panel's own nav test pinned, now on the registry. */
describe('one item, one right', () => {
    const open = (permissions: string[], rank?: number) =>
        ids({ permissions: ['access_control_panel', ...permissions], rank: rank ?? null });

    it('opens «Журнал» on view_action_logs, never on view_all_logs or manage_system alone', () => {
        expect(open(['view_action_logs'])).toContain('audit');
        expect(open(['view_all_logs'])).not.toContain('audit');
        expect(open(['manage_system'])).not.toContain('audit');
    });

    it('opens «Принтери» on manage_printers, not on manage_system', () => {
        expect(open(['manage_printers'])).toContain('printers');
        expect(open(['manage_printers'])).not.toContain('system');
        expect(open(['manage_system'])).not.toContain('printers');
    });

    it('opens «Пристрої» on manage_devices only', () => {
        expect(open(['manage_devices'])).toContain('devices');
        expect(open(['manage_printers', 'manage_system'])).not.toContain('devices');
    });

    it('opens «Розподіл» from rank 5 without a right, and «Нововведення» from 6', () => {
        expect(open([], 4)).not.toContain('personnel');
        expect(open([], 5)).toContain('personnel');
        expect(open([], 5)).not.toContain('changes');
        expect(open([], 6)).toContain('changes');
    });

    it('draws «Виробництво» on its own only for a reader without «Огляд» («КЯ-4»)', () => {
        expect(open(['view_production', 'correct_production'])).toContain('production');
        expect(open(['view_production', 'view_all_logs'])).not.toContain('production');
        expect(open(['correct_production'])).not.toContain('production');
    });
});
