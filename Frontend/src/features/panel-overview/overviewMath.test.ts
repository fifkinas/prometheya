import { describe, expect, it } from 'vitest';

import * as fx from './overviewFixtures';
import {
    computeHall,
    doorHasEvents,
    foremanRows,
    peopleToday,
    seatEvents,
    seatName,
} from './overviewMath';

const DAY = '2026-11-06';

describe('peopleToday', () => {
    it('counts the roster the way the roster does', () => {
        const viewer = fx.staff().find((w) => w.id === fx.VIEWER_ID)?.unique_code ?? null;
        const people = peopleToday(fx.staff(), fx.liveAttendance(DAY), DAY, viewer);
        expect(people).toMatchObject({ listed: 25, present: 19, absent: 4, unmarked: 2 });
        expect(people.reasons.map((r) => [r.label, r.count])).toEqual([
            ['Лікарняний', 2],
            ['Відпустка', 1],
            ['Відгул', 0],
            ['Прогул', 1],
        ]);
    });

    it('leaves the viewer out unless they mark themselves', () => {
        const viewer = fx.staff().find((w) => w.id === fx.VIEWER_ID);
        const all = peopleToday(fx.staff(), [], DAY, null).listed;
        const without = peopleToday(fx.staff(), [], DAY, viewer?.unique_code ?? null).listed;
        expect(all - without).toBe(viewer?.can_mark_self ? 0 : 1);
    });
});

describe('foremanRows', () => {
    it('says a status per foreman, and a count only for a handed-in statement', () => {
        const rows = foremanRows(fx.liveShifts(), fx.liveAttendance(DAY), fx.staff());
        const byName = new Map(rows.map((r) => [r.name.split(' ')[0], r]));
        expect(byName.get('Бондар')).toMatchObject({ chip: 'Чернетка', tone: 'warn' });
        expect(byName.get('Бондар')?.detail).toBe('збережено 12:31');
        expect(byName.get('Мельник')).toMatchObject({ chip: 'Закрита', tone: 'ok' });
        expect(byName.get('Мельник')?.detail).toMatch(/^здано 12:05 · \d+ (людина|людини|людей)$/);
        expect(byName.get('Петренко')?.chip).toBe('Вивантажена');
    });

    it('draws nothing for an empty board', () => {
        expect(foremanRows([], [], fx.staff())).toEqual([]);
    });
});

describe('computeHall', () => {
    const hall = () =>
        computeHall(fx.hallItems(), fx.workplaces(DAY), fx.board(DAY), fx.doorDay(DAY), fx.staff());

    it('counts who sits, what is free and who is expected', () => {
        const live = hall();
        expect(live.seated).toBe(14);
        expect(live.free).toBe(5);
        // Planned at s1_5 but sitting at s1_6: sitting, so not expected.
        expect(live.expected?.map((p) => p.workerId).sort()).toEqual([13, 24, 32]);
    });

    it('marks a planned table nobody has sat at as «чекаємо», not free', () => {
        const live = hall();
        const seats = live.zones.flatMap((z) => z.seats);
        const waiting = seats.filter((s) => s.state === 'expected');
        expect(waiting.map((s) => s.label).sort()).toEqual(
            ['Збірка 1_1', 'Зварка 1_3', 'Пайка 1_1'].sort(),
        );
        // The table planned for somebody who sat elsewhere is free.
        expect(seats.find((s) => s.label === 'Пайка 1_5')?.state).toBe('free');
    });

    it('groups the tables by the zone they stand in, in the floor’s reading order', () => {
        expect(hall().zones.map((z) => [z.name, z.seated, z.active])).toEqual([
            ['Збірка', 2, 4],
            ['Зварка', 4, 6],
            ['Пайка', 5, 8],
            ['Пакування', 3, 4],
        ]);
    });

    it('splits the expected by the door', () => {
        const expected = hall().expected ?? [];
        expect(expected.find((p) => p.workerId === 32)?.doorAt).toBe(fx.at(DAY, '07:58'));
        expect(expected.find((p) => p.workerId === 24)?.doorAt).toBeNull();
    });

    it('knows nobody is expected only when the plan was read', () => {
        const live = computeHall(fx.hallItems(), fx.workplaces(DAY), null, null, fx.staff());
        expect(live.expected).toBeNull();
        expect(live.doorConnected).toBe(false);
    });

    it('counts the seated by station kind for «за столами»', () => {
        expect(hall().seatedByKind).toMatchObject({ assembly: 2, welding: 4, soldering: 5 });
    });
});

describe('doorHasEvents', () => {
    it('is false for a door that answered nothing today', () => {
        expect(doorHasEvents(fx.doorDayEmpty(DAY))).toBe(false);
        expect(doorHasEvents(null)).toBe(false);
        expect(doorHasEvents(fx.doorDay(DAY))).toBe(true);
    });
});

describe('seatEvents', () => {
    it('says a seat a foreman gave once, in the journal’s own words, newest first', () => {
        const events = seatEvents(fx.workplaces(DAY), fx.actionLogs(DAY), fx.doorDay(DAY), DAY, 50);
        const times = events.map((e) => Date.parse(e.at));
        expect([...times].sort((a, b) => b - a)).toEqual(times);
        const journal = events.filter((e) => e.source === 'journal');
        expect(journal.length).toBeGreaterThan(0);
        for (const line of journal) expect(line.text).toMatch(/^(Посадив|Звільнив стіл)/);
        // No «за столом» line repeats a «Посадив» line for the same person and table.
        for (const seat of events.filter((e) => e.source === 'seat')) {
            const table = /«(.+)»/.exec(seat.text)?.[1] ?? '';
            expect(
                journal.some(
                    (j) => j.text.includes(`«${seat.who}»`) && j.text.includes(`«${table}»`),
                ),
            ).toBe(false);
        }
    });

    it('keeps to today and to the limit', () => {
        expect(seatEvents(fx.workplaces(DAY), fx.actionLogs(DAY), null, DAY)).toHaveLength(5);
        expect(seatEvents(fx.workplaces(DAY), fx.actionLogs(DAY), null, '2026-11-05')).toEqual([]);
    });
});

describe('seatName', () => {
    it('is the surname and an initial', () => {
        expect(seatName('Савчук Андрій Петрович')).toBe('Савчук А.');
        expect(seatName('Савчук')).toBe('Савчук');
    });
});
