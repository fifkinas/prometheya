import { describe, expect, it } from 'vitest';

import type { HallItem } from '@/api/production.api';
import { compareCodes, orderTables } from './tableOrder';

/** «Я-19» D5: every list of tables in the scheme's order, the twin of `core/table_order.py`. */

const box = (
    id: string,
    kind: HallItem['kind'],
    x: number,
    y: number,
    w: number,
    h: number,
    payload: HallItem['payload'] = {},
): HallItem => ({ id, kind, x, y, w, h, z: 0, payload });

describe('tableOrder', () => {
    it('sorts codes naturally: a1_2 before a1_10', () => {
        expect(['a1_10', 'a1_2', 'a1_1'].sort(compareCodes)).toEqual(['a1_1', 'a1_2', 'a1_10']);
    });

    it('lists zone by zone in reading order, then outside every zone, then off the scheme', () => {
        const items = [
            box('z-low', 'zone', 0, 400, 400, 200, { label: 'Пайка', letter: 's' }),
            box('z-top', 'zone', 0, 0, 400, 200, { label: 'Збирання', letter: 'a' }),
            box('t1', 'workplace', 10, 410, 40, 40, { workplace_id: 1 }),
            box('t2', 'workplace', 10, 10, 40, 40, { workplace_id: 2 }),
            box('t3', 'workplace', 60, 10, 40, 40, { workplace_id: 3 }),
            box('t4', 'workplace', 900, 900, 40, 40, { workplace_id: 4 }),
        ];
        const rows = [
            { id: 5, code: 'p1_1' },
            { id: 4, code: 'w1_1' },
            { id: 1, code: 's1_1' },
            { id: 3, code: 'a1_10' },
            { id: 2, code: 'a1_2' },
        ];

        expect(orderTables(rows, items).map((row) => row.code)).toEqual([
            'a1_2',
            'a1_10',
            's1_1',
            'w1_1',
            'p1_1',
        ]);
    });

    it('lists a table by the zone it stands in, never by the letter of its code', () => {
        const items = [
            box('z-top', 'zone', 0, 0, 400, 200, { letter: 'a' }),
            box('z-low', 'zone', 0, 400, 400, 200, { letter: 's' }),
            box('t1', 'workplace', 10, 10, 40, 40, { workplace_id: 1 }),
            box('t2', 'workplace', 10, 410, 40, 40, { workplace_id: 2 }),
        ];
        const rows = [
            { id: 2, code: 'a1_1' },
            { id: 1, code: 's1_9' },
        ];

        expect(orderTables(rows, items).map((row) => row.id)).toEqual([1, 2]);
    });
});
