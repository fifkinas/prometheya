import { describe, expect, it } from 'vitest';

import { NAV } from '@/features/control-panel/nav';

import {
    LEGACY_ADDRESSES,
    PANEL_SECTIONS,
    SOURCE_HOME,
    SOURCES,
    openSections,
    sectionLabel,
    sectionsFor,
    sourcePath,
    tabPath,
    type PanelRights,
} from './sections';

/** The open sections as «Section: tab, tab» lines, in the panel's order. */
const shape = (rights: PanelRights) =>
    openSections(rights).map(
        (section) => `${section.label}: ${section.tabs.map((tab) => tab.label).join(', ')}`,
    );

/** The open tabs' addresses, flat. */
const paths = (rights: PanelRights) =>
    openSections(rights).flatMap((section) =>
        section.tabs.map((tab) => `${section.path}/${tab.key}`),
    );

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
    'print_trainee_labels',
    'manage_system',
    'manage_printers',
    'manage_devices',
    'manage_accesses',
    'manage_posts',
    'view_action_logs',
    'submit_reports',
    'register_workers',
    'archive_workers',
];

const FOREMAN = ['submit_reports', 'print_labels', 'register_workers', 'view_all_logs'];

describe('the registry («Р-27d», P-105b)', () => {
    it('is the ten sections of the table, in its order, and the assistant last («ПМ-1a»)', () => {
        expect(PANEL_SECTIONS.map((s) => s.label)).toEqual([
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
            'Асистент',
        ]);
    });

    it('holds the tabs of the table, labels verbatim (R2: none named after its section)', () => {
        expect(
            PANEL_SECTIONS.map((s) => `${s.label}: ${s.tabs.map((t) => t.label).join(' · ')}`),
        ).toEqual([
            'Огляд: Сьогодні · Зал',
            'Зміна: Люди і години · Виробіток · Брак · День',
            'Люди: Список · Явка · Розподіл · Стажування · Оплати · Журнал · Посади',
            'Виробництво: Потік · Виробіток · Замовлення · Відвантаження · Звірка · Графіки · Столи',
            'Друк: Працівники · Стажери · Батареї · Коробки · Запуски друку',
            'Каталог: Батареї · Елементи · Кольори · Інструкції · Назви деталей · Імпорт',
            'Якість: Показники · Налаштування',
            'Склад: Залишки · Рухи · Склади · Авто-списання',
            'Система: Стан · Робочий день · Пристрої · Принтери · Звук · Нововведення',
            'Безпека: Доступи й ключі · Журнал',
            'Асистент: Розмови',
        ]);
        for (const section of PANEL_SECTIONS) {
            for (const tab of section.tabs) expect(tab.label).not.toBe(section.label);
        }
    });

    it('gives every tab a key unique in its section, and every part an id unique in its tab', () => {
        for (const section of PANEL_SECTIONS) {
            const keys = section.tabs.map((tab) => tab.key);
            expect(new Set(keys).size).toBe(keys.length);
            for (const tab of section.tabs) {
                expect(tab.key).toMatch(/^[a-z]+$/);
                const ids = tab.parts.map((part) => part.id);
                expect(new Set(ids).size).toBe(ids.length);
            }
        }
    });

    it('keeps a source for each of the seventeen control-panel ids, the three brought in and the partner’s floor', () => {
        for (const { id } of NAV) expect(SOURCES[id]?.behindDoor).toBe(true);
        expect(SOURCES.shift.behindDoor).toBe(false);
        expect(SOURCES.staff.behindDoor).toBe(false);
        // «ЗВ-4»: behind the door, and no bundle list shuts it.
        expect(SOURCES.floor).toEqual({
            id: 'floor',
            permission: 'view_floor',
            behindDoor: true,
            listedAs: null,
        });
        // «ПМ-1a»: the assistant, on its own right and never behind the door.
        expect(SOURCES.assistant.behindDoor).toBe(false);
        expect(Object.keys(SOURCE_HOME)).toHaveLength(NAV.length + 5);
    });

    it('sends every source home to a tab that exists', () => {
        for (const [section, tab] of Object.values(SOURCE_HOME)) {
            const s = PANEL_SECTIONS.find((entry) => entry.path === section);
            expect(s?.tabs.some((entry) => entry.key === tab)).toBe(true);
        }
    });

    it('maps every address of the eight-section panel; one both maps share means one place', () => {
        expect(Object.keys(LEGACY_ADDRESSES)).toHaveLength(21);
        const shared: string[] = [];
        for (const [address, source] of Object.entries(LEGACY_ADDRESSES)) {
            const [section, tab] = address.split('/');
            const now = PANEL_SECTIONS.find((s) => s.path === section)?.tabs.some(
                (t) => t.key === tab,
            );
            if (!now) continue;
            shared.push(address);
            // An address both panels know leads where its item lives now.
            expect(SOURCE_HOME[source].join('/')).toBe(address);
        }
        expect(shared).toEqual([
            'people/payments',
            'production/orders',
            'system/printers',
            'system/devices',
        ]);
    });

    it('addresses a tab under its section, and an old item where it lives now', () => {
        expect(tabPath('people', 'list')).toBe('/panel/people/list');
        expect(sourcePath('orders')).toBe('/panel/production/orders');
        expect(sourcePath('staff')).toBe('/panel/people/list');
        expect(sourcePath('audit')).toBe('/panel/security/journal');
        expect(sourcePath('door')).toBe('/panel/people/attendance');
    });
});

describe('openSections', () => {
    it('gives the director all ten sections in the order of the table', () => {
        expect(
            openSections({ permissions: DIRECTOR, allowed: null, rank: 6 }).map((s) => s.label),
        ).toEqual([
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
    });

    it('gives a foreman without the door his shift, the people list, printing and his moves', () => {
        expect(shape({ permissions: FOREMAN, allowed: null, rank: 3 })).toEqual([
            'Зміна: Люди і години, Виробіток, Брак',
            'Люди: Список, Явка, Стажування',
            'Друк: Працівники, Батареї, Коробки',
            'Склад: Рухи',
        ]);
    });

    it('adds «Огляд», «День», «Каталог» and «Якість» once the same foreman holds the door', () => {
        const rights = {
            permissions: [...FOREMAN, 'access_control_panel'],
            allowed: null,
            rank: 3,
        };
        expect(shape(rights)).toEqual([
            'Огляд: Сьогодні, Зал',
            'Зміна: Люди і години, Виробіток, Брак, День',
            'Люди: Список, Явка, Стажування',
            'Виробництво: Графіки',
            'Друк: Працівники, Батареї, Коробки',
            'Каталог: Батареї, Елементи, Кольори, Імпорт',
            'Якість: Показники, Налаштування',
            'Склад: Рухи',
            'Система: Принтери',
        ]);
    });

    it('gives the partner from Dnipro «Замовлення» and «Відвантаження» alone', () => {
        const rights = {
            permissions: ['access_control_panel', 'manage_orders'],
            allowed: ['orders'],
            rank: 1,
        };
        expect(shape(rights)).toEqual(['Виробництво: Замовлення, Відвантаження']);
    });

    it('narrows to the bundle’s list: a list of «Склад» opens «Склад» only', () => {
        const rights = {
            permissions: ['access_control_panel', 'view_warehouse', 'view_all_logs'],
            allowed: ['warehouse'],
            rank: 4,
        };
        expect(shape(rights)).toEqual(['Склад: Залишки, Рухи, Склади, Авто-списання']);
    });

    it('never widens past the rights: a listed item without its right stays shut', () => {
        const rights = {
            permissions: ['access_control_panel', 'view_all_logs'],
            allowed: ['main', 'printers'],
            rank: 4,
        };
        // «Принтери» opens by the print matrix that came out of «Огляд», not by the list.
        expect(paths(rights)).toEqual([
            'overview/today',
            'overview/hall',
            'shift/day',
            // The day's roster opens «Явка» by `main`, the list leaves «Люди» shut otherwise.
            'people/attendance',
            'production/charts',
            'system/printers',
        ]);
        const printers = openSections(rights)
            .find((s) => s.path === 'system')
            ?.tabs.find((t) => t.key === 'printers');
        expect(printers?.open).toEqual(['matrix']);
    });

    it('opens «Доступи й ключі» on either of its two rights, behind the door', () => {
        expect(paths({ permissions: ['access_control_panel', 'manage_accesses'] })).toEqual([
            'security/access',
        ]);
        expect(paths({ permissions: ['manage_accesses', 'manage_system'] })).toEqual([]);
    });

    it('opens nothing for the panel right alone below the ranks that open tabs', () => {
        expect(openSections({ permissions: ['access_control_panel'], rank: 4 })).toEqual([]);
    });

    it('puts «Друк» on print_labels AND (the door OR the shift report)', () => {
        expect(paths({ permissions: ['print_labels'] })).toEqual([]);
        expect(paths({ permissions: ['print_labels', 'access_control_panel'] })).toContain(
            'print/workers',
        );
        expect(paths({ permissions: ['print_labels', 'submit_reports'] })).toContain(
            'print/workers',
        );
    });
});

describe('sectionLabel', () => {
    it('names an old item by the section and tab it lives in now', () => {
        expect(sectionLabel('orders')).toBe('Виробництво › Замовлення');
        expect(sectionLabel('warehouse')).toBe('Склад › Залишки');
        expect(sectionLabel('audit')).toBe('Безпека › Журнал');
        expect(sectionLabel('people')).toBe('Люди › Список');
    });
});

describe('sectionsFor', () => {
    it('names the partner’s two tabs under «Виробництво»', () => {
        expect(sectionsFor(['manage_orders'], ['orders'])).toEqual([
            'Виробництво › Замовлення',
            'Виробництво › Відвантаження',
        ]);
    });

    it('names every tab the rights open behind the door when the bundle is not narrowed', () => {
        expect(sectionsFor(['manage_printers', 'view_action_logs'])).toEqual([
            'Система › Принтери',
            'Безпека › Журнал',
        ]);
        expect(sectionsFor(['manage_printers', 'view_action_logs'], null)).toEqual([
            'Система › Принтери',
            'Безпека › Журнал',
        ]);
    });

    it('names the overlap of the rights and the bundle’s list, never more', () => {
        expect(
            sectionsFor(['view_all_logs', 'manage_printers'], ['main', 'printers', 'audit']),
        ).toEqual([
            'Огляд',
            'Зміна › День',
            // The day's roster, by `main` since 13.11.2026.
            'Люди › Явка',
            'Виробництво › Графіки',
            'Система › Принтери',
        ]);
    });

    it('never names what was never behind the door: the shift and the HR page', () => {
        // «Якість» opens whole, so it is named by the section alone.
        const named = sectionsFor(['submit_reports', 'view_all_logs'], ['quality']);
        expect(named).toEqual(['Якість']);
    });

    it('leaves «Розподіл» out without a rank and below 5, and lists it from 5', () => {
        const rights = ['view_all_logs'];
        expect(sectionsFor(rights)).not.toContain('Люди › Розподіл');
        expect(sectionsFor(rights, null, 4)).not.toContain('Люди › Розподіл');
        expect(sectionsFor(rights, null, 5)).toContain('Люди › Розподіл');
        // «Ю»: rank 6 opens «Нововведення» as well.
        expect(sectionsFor(rights, null, 5)).not.toContain('Система › Нововведення');
        expect(sectionsFor(rights, null, 6)).toContain('Система › Нововведення');
    });

    // «Явка» itself opens behind the door by the day's roster (`main`) since
    // 13.11.2026, so the door's own part is what this rule is read from.
    it('needs rank 5 and view_all_logs, both, for «Прохідна» in «Явка» («ХК-6»)', () => {
        const attendance = (permissions: string[], rank: number) =>
            openSections({ permissions: ['access_control_panel', ...permissions], rank })
                .find((s) => s.path === 'people')
                ?.tabs.find((t) => t.key === 'attendance')?.open ?? [];
        expect(attendance(['view_all_logs'], 4)).not.toContain('door');
        expect(attendance([], 6)).not.toContain('door');
        expect(attendance(['view_all_logs'], 5)).toContain('door');
        expect(sectionsFor(['view_all_logs'], null, 4)).toContain('Люди › Явка');
        expect(sectionsFor([], null, 6)).not.toContain('Люди › Явка');
    });
});

/** The per-right rules the control panel's own nav test pinned, now on the registry. */
describe('one tab, one right', () => {
    const open = (permissions: string[], rank?: number) =>
        paths({ permissions: ['access_control_panel', ...permissions], rank: rank ?? null });

    it('opens «Журнал» on view_action_logs, never on view_all_logs or manage_system alone', () => {
        expect(open(['view_action_logs'])).toContain('security/journal');
        expect(open(['view_all_logs'])).not.toContain('security/journal');
        expect(open(['manage_system'])).not.toContain('security/journal');
    });

    it('opens «Принтери» on manage_printers, not on manage_system', () => {
        expect(open(['manage_printers'])).toContain('system/printers');
        expect(open(['manage_printers'])).not.toContain('system/state');
        expect(open(['manage_system'])).not.toContain('system/printers');
    });

    it('opens «Пристрої» on manage_devices, and on manage_system for «Пароль планшетів»', () => {
        expect(open(['manage_devices'])).toContain('system/devices');
        expect(open(['manage_printers'])).not.toContain('system/devices');
        expect(open(['manage_system'])).toContain('system/devices');
    });

    it('opens «Розподіл» from rank 5 without a right, and «Нововведення» from 6', () => {
        expect(open([], 4)).not.toContain('people/board');
        expect(open([], 5)).toContain('people/board');
        expect(open([], 5)).not.toContain('system/changes');
        expect(open([], 6)).toContain('system/changes');
    });

    it('opens the floor for a reader of it, by «Огляд» or on its own («КЯ-4»)', () => {
        expect(open(['view_production', 'correct_production'])).toContain('production/flow');
        expect(open(['view_production', 'view_all_logs'])).toContain('production/flow');
        expect(open(['view_all_logs'])).not.toContain('production/flow');
        expect(open(['correct_production'])).not.toContain('production/flow');
    });

    it('opens «Столи» on manage_production only', () => {
        expect(open(['view_production'])).not.toContain('production/tables');
        expect(open(['view_production', 'manage_production'])).toContain('production/tables');
    });
});
