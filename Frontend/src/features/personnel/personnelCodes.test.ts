import { describe, expect, it } from 'vitest';

import type { StaffMember } from '@/api/admin.api';
import type { PersonnelItem } from '@/api/personnel.api';
import { SNAP } from '@/features/hall/hallCodes';
import {
    findAbsenceReason,
    type AttendanceStatus,
} from '@/features/control-panel/sections/director.utils';
import {
    addColumn,
    addRow,
    attendanceLine,
    dayLabel,
    dayWords,
    dropPerson,
    heightFor,
    rosterCounts,
    ruleChip,
    slotFor,
    stripDays,
    canAddColumn,
    canAddRow,
    firstPlaceIn,
    fitAtMost,
    frameCounts,
    insideFrame,
    makeFrame,
    makeTable,
    NEW_FRAME,
    makeText,
    pickerGroups,
    placePerson,
    removeColumn,
    removeRow,
    setCell,
    settleTable,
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

const LABELS: Record<string, string> = { solderer: 'Паяльщик', welder: 'Зварник' };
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
        // «Я-3»: two cells by one. 300 − 40 = 260, 210 − 20 = 190 → the 20 px snap.
        expect(card.x).toBe(260);
        expect(card.y).toBe(200);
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

        expect(groups.map((g) => g.label)).toEqual(['Паяльщик', 'Зварник']);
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

const frameAt = (id: string, x: number, y: number, w = 480, h = 320): PersonnelItem => ({
    id,
    kind: 'frame',
    x,
    y,
    w,
    h,
    z: -1,
    payload: { label: 'Пайка' },
});

const cardAt = (workerId: number, x: number, y: number): PersonnelItem => ({
    ...onBoard(workerId),
    x,
    y,
});

describe('a frame and its count', () => {
    it('goes under everything already on the board, named', () => {
        const frame = makeFrame(400, 300, [onBoard(1, -3), onBoard(2, 6)]);

        expect(frame).toMatchObject({
            kind: 'frame',
            w: SIZES.frame.w,
            h: SIZES.frame.h,
            z: -4,
            payload: { label: NEW_FRAME },
        });
        expect(frame.id).toBe('frame-1');
    });

    it('counts a card by its centre, the border included', () => {
        const frame = frameAt('frame-1', 0, 0);

        // Centre (80, 40): inside.
        expect(insideFrame(frame, cardAt(1, 0, 0))).toBe(true);
        // Centre (480, 320): on the corner, still inside.
        expect(insideFrame(frame, cardAt(2, 400, 280))).toBe(true);
        // Half the card over the right border, centre (500, 40): outside.
        expect(insideFrame(frame, cardAt(3, 420, 0))).toBe(false);
    });

    it('counts only person cards, and a card in two overlapping frames in both', () => {
        const items: PersonnelItem[] = [
            frameAt('frame-1', 0, 0),
            frameAt('frame-2', 200, 0),
            cardAt(1, 220, 20),
            cardAt(2, 20, 20),
            { ...cardAt(3, 40, 120), id: 'text-1', kind: 'text', payload: { text: 'x' } },
            cardAt(4, 2000, 2000),
        ];

        const counts = frameCounts(items);

        expect(counts.get('frame-1')).toBe(2);
        expect(counts.get('frame-2')).toBe(1);
        expect(counts.has('person-1')).toBe(false);
    });

    it('aims the next card at the frame’s first place, under its name', () => {
        const frame = frameAt('frame-1', 400, 200);
        const at = firstPlaceIn(frame);
        const card = placePerson(9, at.x, at.y, [frame]);

        expect(card).toMatchObject({ x: 420, y: 240 });
        expect(insideFrame(frame, card)).toBe(true);
    });
});

const status = (over: Partial<AttendanceStatus>): AttendanceStatus => ({
    kind: 'unmarked',
    mark: null,
    reason: null,
    foreman: null,
    markedAt: null,
    commentTip: null,
    hours: 0,
    minutes: 0,
    isStandard: false,
    isPreliminary: false,
    ...over,
});

describe('today’s mark on a card', () => {
    it('says here with the hours so far, or here alone before the first minute', () => {
        expect(attendanceLine(status({ kind: 'present', hours: 2, minutes: 15 }))).toEqual({
            text: 'На зміні · 2г 15хв',
            dot: 'bg-accent',
            preliminary: false,
        });
        expect(attendanceLine(status({ kind: 'present', isStandard: true })).text).toBe('На зміні');
        expect(attendanceLine(status({ kind: 'present', isStandard: true })).dot).toBe(
            'bg-success',
        );
    });

    it('says away with the reason, the roster’s colour, and the draft flag', () => {
        const sick = attendanceLine(
            status({
                kind: 'absent',
                reason: findAbsenceReason('sick') ?? null,
                isPreliminary: true,
            }),
        );

        expect(sick).toEqual({ text: 'Лікарняний', dot: 'bg-info', preliminary: true });
        expect(attendanceLine(status({ kind: 'absent' })).text).toBe('Прогул');
    });

    it('says not marked, and needs no mark for management', () => {
        expect(attendanceLine(status({})).text).toBe('Без відмітки');
        expect(attendanceLine(status({}), true).text).toBe('Не потребує відмітки');
    });
});

// =============================================================================
// «И-6d»: the table cards and the day plan
// =============================================================================

const desk = (
    id: string,
    payload: Partial<PersonnelItem['payload']> = {},
    over: Partial<PersonnelItem> = {},
): PersonnelItem => ({
    id,
    kind: 'workplace',
    x: 400,
    y: 0,
    w: 200,
    h: 200,
    z: -1,
    payload: { workplace_id: 7, people: [], posts: [], note: null, ...payload },
    ...over,
});
const personAt = (workerId: number, x: number, y: number): PersonnelItem => ({
    ...placePerson(workerId, 0, 0, []),
    id: `person-${workerId}`,
    x,
    y,
    z: 3,
});

describe('ruleChip', () => {
    const names = (id: number) => ({ 1: 'Бондар І. П.', 2: 'Шевчук О.' })[id];
    const posts = (code: string) => ({ welder: 'Зварник', solderer: 'Паяльщик' })[code] ?? code;

    it('says «Будь-хто» for a table with no rule', () => {
        expect(ruleChip(desk('d'), names, posts)).toBe('Будь-хто');
    });

    it('names the posts', () => {
        expect(ruleChip(desk('d', { posts: ['solderer', 'welder'] }), names, posts)).toBe(
            'Лише: Паяльщик, Зварник',
        );
    });

    it('names the people, and a number for one the roster does not hold', () => {
        expect(ruleChip(desk('d', { people: [1, 2, 9] }), names, posts)).toBe(
            'Закріплено: Бондар І. П., Шевчук О., №9',
        );
    });
});

describe('dropPerson', () => {
    it('snaps a person dropped on a table into its slot and names him on it', () => {
        const table = desk('d', { posts: ['welder'] });
        const moved = personAt(1, 430, 60);

        const next = dropPerson([table, moved], moved);

        const card = next.find((item) => item.id === 'person-1');
        expect(next.find((item) => item.id === 'd')?.payload).toMatchObject({
            people: [1],
            posts: [],
        });
        expect(card).toMatchObject(slotFor(table, 0));
        expect(card?.z).toBeGreaterThan(table.z);
    });

    it('adds a second person under the first and grows the table to fit', () => {
        // A table exactly one person tall: the second must grow it.
        const table = desk('d', { people: [1] }, { h: heightFor(1) });
        const moved = personAt(2, 430, 60);

        const next = dropPerson([table, moved], moved);

        const grown = next.find((item) => item.id === 'd');
        expect(grown?.payload.people).toEqual([1, 2]);
        expect(heightFor(2)).toBeGreaterThan(table.h);
        expect(grown?.h).toBe(heightFor(2));
        expect(next.find((item) => item.id === 'person-2')).toMatchObject(slotFor(table, 1));
    });

    it('takes nobody past three', () => {
        const table = desk('d', { people: [1, 2, 3] });
        const moved = personAt(4, 430, 60);

        const next = dropPerson([table, moved], moved);

        expect(next.find((item) => item.id === 'd')?.payload.people).toEqual([1, 2, 3]);
        expect(next.find((item) => item.id === 'person-4')).toEqual(moved);
    });

    it('clears a person dragged off his table', () => {
        const table = desk('d', { people: [1] });
        const moved = personAt(1, 0, 600);

        const next = dropPerson([table, moved], moved);

        expect(next.find((item) => item.id === 'd')?.payload.people).toEqual([]);
    });

    it('moves a person from one table to another', () => {
        const first = desk('a', { people: [1] });
        const second = desk('b', { workplace_id: 8 }, { x: 800 });
        const moved = personAt(1, 830, 60);

        const next = dropPerson([first, second, moved], moved);

        expect(next.find((item) => item.id === 'a')?.payload.people).toEqual([]);
        expect(next.find((item) => item.id === 'b')?.payload.people).toEqual([1]);
    });

    it('leaves the rule alone for a nudge inside his own table', () => {
        const table = desk('d', { people: [1] });
        const moved = personAt(1, 440, 60);

        const next = dropPerson([table, moved], moved);

        expect(next.find((item) => item.id === 'd')).toEqual(table);
        expect(next.find((item) => item.id === 'person-1')).toEqual(moved);
    });
});

describe('settleTable after the table moved on the scheme', () => {
    // The table stood at x 400 when person 1 was seated; the scheme moved it
    // to x 1000 since, and the card it seated was left at the old place.
    const moved = desk('d', { people: [1] }, { x: 1000, y: 400 });
    const seated = personAt(1, 430, 60);

    it('moves the one who left out beside the table where it stands now', () => {
        const next = settleTable([moved, seated], {
            ...moved,
            payload: { ...moved.payload, people: [] },
        });

        expect(next.find((item) => item.id === 'person-1')).toMatchObject({
            x: moved.x + moved.w + SNAP,
            y: moved.y,
        });
    });

    it('seats the one who joined in the table’s slot where it stands now', () => {
        const newcomer = personAt(2, 0, 0);

        const next = settleTable([moved, seated, newcomer], {
            ...moved,
            payload: { ...moved.payload, people: [1, 2] },
        });

        const table = next.find((item) => item.id === 'd')!;
        expect(next.find((item) => item.id === 'person-2')).toMatchObject(slotFor(table, 1));
        expect(slotFor(table, 1).x).toBeGreaterThanOrEqual(moved.x);
        // Nobody who stayed is moved.
        expect(next.find((item) => item.id === 'person-1')).toEqual(seated);
    });
});

describe('the camera a day opens with, on a phone', () => {
    it('fits the whole seeded hall at 375 px, the left room included', () => {
        const hall = [
            { id: 'room-1', kind: 'room', x: -60, y: -20, w: 960, h: 2240, z: -1, payload: {} },
            { id: 'room-2', kind: 'room', x: 1140, y: -20, w: 880, h: 2160, z: -1, payload: {} },
        ];

        const view = fitAtMost(hall, 375, 480);

        expect((-60 - view.x) * view.scale).toBeGreaterThanOrEqual(0);
        expect((2020 - view.x) * view.scale).toBeLessThanOrEqual(375 + 1e-6);
        expect((2220 - view.y) * view.scale).toBeLessThanOrEqual(480 + 1e-6);
    });
});

describe('rosterCounts and the picker', () => {
    const people: StaffMember[] = [
        { id: 1, full_name: 'Бондар Ірина', specialization: 'solderer' } as StaffMember,
        { id: 2, full_name: 'Шевчук Олег', specialization: 'welder' } as StaffMember,
        { id: 3, full_name: 'Партнер', specialization: 'x', is_external: true } as StaffMember,
    ];

    it('counts who the plan puts at a table, out of the people offered', () => {
        expect(rosterCounts(people, [desk('d', { people: [2] })])).toEqual({
            placed: 1,
            total: 2,
            without: 1,
        });
    });

    it('carries the table card a person is planned at', () => {
        const table = desk('d', { people: [2] });
        const groups = pickerGroups(people, [table], (code) => code);

        expect(
            groups.flatMap((g) => g.people.map((p) => [p.worker.id, p.seat?.id ?? null])),
        ).toEqual([
            [1, null],
            [2, 'd'],
        ]);
    });
});

describe('the strip', () => {
    it('is today and the seven days after it', () => {
        expect(stripDays('2026-10-30')).toEqual([
            '2026-10-30',
            '2026-10-31',
            '2026-11-01',
            '2026-11-02',
            '2026-11-03',
            '2026-11-04',
            '2026-11-05',
            '2026-11-06',
        ]);
    });

    it('names today, tomorrow, and then the weekday with the date', () => {
        expect(dayLabel('2026-10-16', '2026-10-16')).toBe('Сьогодні');
        expect(dayLabel('2026-10-17', '2026-10-16')).toBe('Завтра');
        expect(dayLabel('2026-10-19', '2026-10-16')).toBe('Пн 19.10');
        expect(dayWords('2026-10-19')).toBe('19.10.2026');
    });
});
