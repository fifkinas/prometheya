import { describe, expect, it } from 'vitest';

import type { StaffMember } from '@/api/admin.api';
import type { PersonnelItem } from '@/api/personnel.api';
import {
    addColumn,
    addRow,
    canAddColumn,
    canAddRow,
    makeTable,
    makeText,
    pickerGroups,
    placePerson,
    removeColumn,
    removeRow,
    setCell,
    SIZES,
    TABLE_MAX_COLS,
    TABLE_MAX_ROWS,
    CELL_MAX,
} from './personnelCodes';

const person = (id: number, name: string, over: Partial<StaffMember> = {}): StaffMember => ({
    id,
    unique_code: String(100 + id),
    full_name: name,
    specialization: 'solderer',
    system_role: 'worker',
    is_hidden: false,
    today_total: 0,
    today_output: 0,
    spec_order: 1,
    ...over,
});

const LABELS: Record<string, string> = { solderer: 'Паяльник', welder: 'Зварник' };
const label = (code: string) => LABELS[code] ?? code;

const onBoard = (workerId: number, z = 1): PersonnelItem => ({
    id: `person-${workerId}`,
    kind: 'person',
    x: 0,
    y: 0,
    w: 160,
    h: 80,
    z,
    payload: { worker_id: workerId },
});

describe('a new item on the board', () => {
    it('centres a person card on the point, on the snap, above everything', () => {
        const card = placePerson(9, 300, 210, [onBoard(1, 4)]);

        expect(card).toMatchObject({ kind: 'person', w: SIZES.person.w, h: SIZES.person.h, z: 5 });
        // 300 − 80 = 220, 210 − 40 = 170 → the 20 px snap.
        expect(card.x).toBe(220);
        expect(card.y).toBe(180);
        expect(card.payload).toEqual({ worker_id: 9 });
        // `person-1` is taken by the card already there.
        expect(card.id).toBe('person-2');
    });

    it('takes the first free id of its kind', () => {
        const items = [{ ...onBoard(1), id: 'person-1' }];

        expect(placePerson(2, 0, 0, items).id).toBe('person-2');
        expect(makeText(0, 0, items).id).toBe('text-1');
    });

    it('starts a note with words and a table with three rows of three empty cells', () => {
        expect(makeText(0, 0, []).payload.text).toBe('Новий текст');
        expect(makeTable(0, 0, []).payload.rows).toEqual([
            ['', '', ''],
            ['', '', ''],
            ['', '', ''],
        ]);
    });
});

describe('who «Додати людину» offers', () => {
    const roster = [
        person(1, 'Шевчук Олег', { specialization: 'welder', spec_order: 2 }),
        person(2, 'Бондар Ірина'),
        person(3, 'Андрієнко Павло'),
        person(4, 'Партнер Дніпро', { is_external: true }),
        person(5, 'Прихований Іван', { is_hidden: true }),
    ];

    it('leaves out an outside partner and a hidden person', () => {
        const ids = pickerGroups(roster, [], label).flatMap((g) =>
            g.people.map((p) => p.worker.id),
        );

        expect(ids).not.toContain(4);
        expect(ids).not.toContain(5);
    });

    it('groups by post in the roster order and keeps the placed, muted', () => {
        const groups = pickerGroups(roster, [onBoard(2)], label);

        expect(groups.map((g) => g.label)).toEqual(['Паяльник', 'Зварник']);
        expect(groups[0]?.people.map((p) => [p.worker.full_name, p.placed])).toEqual([
            ['Андрієнко Павло', false],
            ['Бондар Ірина', true],
        ]);
    });

    it('finds by any part of the name, whatever the case', () => {
        const groups = pickerGroups(roster, [], label, 'бонд');

        expect(groups.flatMap((g) => g.people.map((p) => p.worker.id))).toEqual([2]);
    });
});

describe('the table', () => {
    it('writes one cell and cuts it at the cap', () => {
        const rows = setCell([['a', 'b']], 0, 1, 'x'.repeat(CELL_MAX + 5));

        expect(rows[0]?.[0]).toBe('a');
        expect(rows[0]?.[1]).toHaveLength(CELL_MAX);
    });

    it('grows to the caps and no further', () => {
        let rows = [['']];
        for (let i = 0; i < TABLE_MAX_ROWS + 3; i += 1) rows = addRow(rows);
        for (let i = 0; i < TABLE_MAX_COLS + 3; i += 1) rows = addColumn(rows);

        expect(rows).toHaveLength(TABLE_MAX_ROWS);
        expect(rows[0]).toHaveLength(TABLE_MAX_COLS);
        expect(canAddRow(rows)).toBe(false);
        expect(canAddColumn(rows)).toBe(false);
    });

    it('keeps one row and one column at least', () => {
        const rows = removeColumn(removeRow([['a']]));

        expect(rows).toEqual([['a']]);
    });
});
