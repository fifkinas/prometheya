import { describe, expect, it } from 'vitest';

import type { MyTables, TakeableTable } from '@/api/authService';
import type { HallItem } from '@/api/production.api';

import { ALL_TABLES, OFF_PLAN, asCanvasTable, groupTables, searchTables } from './tableGroups';

function table(id: number, code: string, extra: Partial<TakeableTable> = {}): TakeableTable {
    return {
        id,
        code,
        label_uk: `Стіл ${code}`,
        station_kind: null,
        is_active: true,
        occupant: null,
        may_take: true,
        refusal: null,
        allowed_posts_labels: [],
        on_plan: false,
        ...extra,
    };
}

const zone = (id: string, letter: string, x: number, y = 0): HallItem => ({
    id,
    kind: 'zone',
    x,
    y,
    w: 200,
    h: 200,
    z: 0,
    payload: { label: `Ділянка ${letter}`, letter },
});

const at = (workplaceId: number, x: number, y = 40): HallItem => ({
    id: `wp-${workplaceId}`,
    kind: 'workplace',
    x,
    y,
    w: 40,
    h: 40,
    z: 2,
    payload: { workplace_id: workplaceId },
});

const OCCUPIED = {
    seat_id: 1009,
    worker_id: 9,
    full_name: 'Хтось Інший',
    bound_at: '2026-09-26T05:00:00Z',
};

describe('groupTables', () => {
    it('puts the person’s zone first and the rest in plan order', () => {
        const data: MyTables = {
            tables: [table(1, 'a1_1'), table(2, 'w1_1'), table(3, 's1_1')],
            plan: {
                version: 1,
                items: [
                    zone('zone-a', 'a', 0, 300),
                    zone('zone-s', 's', 0),
                    zone('zone-w', 'w', 300),
                    at(1, 40, 340),
                    at(2, 340),
                    at(3, 40),
                ],
            },
            home_letter: 'w',
        };

        const groups = groupTables(data);

        expect(groups.map((group) => [group.letter, group.home])).toEqual([
            ['w', true],
            ['s', false],
            ['a', false],
        ]);
    });

    it('orders free, then occupied, then refused inside a zone', () => {
        const data: MyTables = {
            tables: [
                table(1, 'w1_1', { may_take: false, refusal: 'ні' }),
                table(2, 'w1_2', { occupant: OCCUPIED }),
                table(3, 'w1_3'),
            ],
            plan: { version: 1, items: [zone('zone-w', 'w', 0), at(1, 10), at(2, 60), at(3, 110)] },
            home_letter: null,
        };

        const [group] = groupTables(data);

        expect(group?.tables.map((t) => t.code)).toEqual(['w1_3', 'w1_2', 'w1_1']);
        expect(group?.free).toBe(1);
    });

    it('leaves switched-off tables out and puts tables off the plan last', () => {
        const data: MyTables = {
            tables: [table(1, 'w1_1'), table(2, 'x1', { is_active: false }), table(3, 'loose')],
            plan: { version: 1, items: [zone('zone-w', 'w', 0), at(1, 10)] },
            home_letter: null,
        };

        const groups = groupTables(data);

        expect(groups.map((group) => group.title)).toEqual(['Ділянка w', OFF_PLAN]);
        expect(groups.flatMap((group) => group.tables.map((t) => t.code))).toEqual([
            'w1_1',
            'loose',
        ]);
    });

    it('is one list when there is no plan yet, and nothing when there is no table', () => {
        const groups = groupTables({ tables: [table(1, 'a')], plan: null, home_letter: 'w' });
        expect(groups.map((group) => group.title)).toEqual([ALL_TABLES]);

        expect(groupTables({ tables: [], plan: null, home_letter: null })).toEqual([]);
    });
});

describe('searchTables', () => {
    it('finds by code or name, any case, and nothing for an empty query', () => {
        const groups = groupTables({
            tables: [table(1, 's4_8', { label_uk: 'Пайка 4_8' }), table(2, 'w1_1')],
            plan: null,
            home_letter: null,
        });

        expect(searchTables(groups, 'S4').map((t) => t.code)).toEqual(['s4_8']);
        expect(searchTables(groups, 'пайка').map((t) => t.code)).toEqual(['s4_8']);
        expect(searchTables(groups, '  ')).toEqual([]);
    });
});

describe('asCanvasTable', () => {
    it('draws the occupant with no payroll number and no printer', () => {
        const drawn = asCanvasTable(table(1, 'w1_1', { occupant: OCCUPIED }));

        expect(drawn.binding?.full_name).toBe('Хтось Інший');
        expect(drawn.binding).not.toHaveProperty('unique_code');
        expect(drawn.printer_id).toBeNull();
    });
});
