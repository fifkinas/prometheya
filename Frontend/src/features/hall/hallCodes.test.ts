import { describe, expect, it } from 'vitest';

import type { HallItem, WorkplaceWithBinding } from '@/api/production.api';
import {
    ADDABLE,
    bounds,
    drawingOrder,
    fitView,
    isLine,
    makeItem,
    MIN_SCALE,
    moveItem,
    pinchView,
    placeTable,
    resizeItem,
    restack,
    rotateItem,
    suggestCode,
    TABLE_NEEDS_A_ZONE,
    tablesOffPlan,
    takenCodes,
    zoneAt,
    zoneColorAt,
    zoomAbout,
} from './hallCodes';

const zone = (id: string, letter: string | null, x: number, y: number, z = 0): HallItem => ({
    id,
    kind: 'zone',
    x,
    y,
    w: 400,
    h: 200,
    z,
    payload: { label: `Ділянка ${id}`, letter },
});

const table = (id: number, code: string, active = true): WorkplaceWithBinding => ({
    id,
    code,
    station_kind: 'soldering',
    label_uk: `Стіл ${code}`,
    is_active: active,
    display_order: 9999,
    allowed_posts: null,
    binding: null,
    printer_id: null,
    printer_label: null,
});

describe('suggestCode', () => {
    it('starts an empty zone at row 1, place 1', () => {
        expect(suggestCode('s', [])).toBe('s1_1');
        expect(suggestCode('s', ['w1_1', 'w1_2'])).toBe('s1_1');
    });

    it('continues the highest row after its last place', () => {
        expect(suggestCode('s', ['s1_1', 's1_2', 's4_7', 's4_8', 's2_9'])).toBe('s4_9');
    });

    it('never offers a code that is already taken', () => {
        expect(suggestCode('p', ['p1_1', 'p1_2', 'p1_3'])).toBe('p1_4');
        expect(suggestCode('p', ['p3_1', 'p3_2', 'p3_3', 'p3_4'])).toBe('p3_5');
    });
});

describe('zoneAt and makeItem', () => {
    const items = [zone('a', 's', 0, 0), zone('b', 'w', 0, 400), zone('c', null, 800, 0)];

    it('finds the zone under a point, the topmost when zones overlap', () => {
        expect(zoneAt(items, 10, 10)?.id).toBe('a');
        expect(zoneAt(items, 10, 450)?.id).toBe('b');
        expect(zoneAt(items, 600, 600)).toBeNull();
        const overlap = [...items, zone('top', 'p', 0, 0, 5)];
        expect(zoneAt(overlap, 10, 10)?.id).toBe('top');
    });

    it('codes a new table by the zone it lands in and names it by the letter', () => {
        const made = makeItem('workplace', 30, 30, items, new Set(['s1_1', 's1_2']));

        expect(typeof made).not.toBe('string');
        const item = made as HallItem;
        expect(item.payload).toEqual({
            planned_code: 's1_3',
            label_uk: 'Пайка 1_3',
            station_kind: 'soldering',
        });
        // «Я-3»: a new table is two cells by one.
        expect([item.x, item.y, item.w, item.h]).toEqual([40, 40, 80, 40]);
    });

    it('makes a table in zone «p» a packing table («ЗВ-3»)', () => {
        const packing = [zone('p', 'p', 0, 0)];
        const item = makeItem('workplace', 10, 10, packing, new Set()) as HallItem;
        expect(item.payload.station_kind).toBe('packing');
        expect(item.payload.label_uk).toBe('Упаковка 1_1');
    });

    it('gives a balancer table no stage: it scans nothing until somebody says so', () => {
        const balancer = [zone('b', 'b', 0, 0)];
        const item = makeItem('workplace', 10, 10, balancer, new Set()) as HallItem;
        expect(item.payload.station_kind).toBeNull();
        expect(item.payload.label_uk).toBe('Балансир 1_1');
    });

    it('refuses a table outside every zone, or in a zone with no letter, with the sentence', () => {
        expect(makeItem('workplace', 600, 600, items, new Set())).toBe(TABLE_NEEDS_A_ZONE);
        expect(makeItem('workplace', 810, 10, items, new Set())).toBe(TABLE_NEEDS_A_ZONE);
    });

    it('puts a new zone under everything and anything else on top', () => {
        const newZone = makeItem('zone', 0, 0, items, new Set()) as HallItem;
        const rack = makeItem('rack', 0, 0, items, new Set()) as HallItem;
        expect(newZone.z).toBe(0);
        expect(rack.z).toBe(1);
        expect(rack.id).toBe('rack-1');
    });
});

describe('geometry', () => {
    const box = zone('a', 's', 0, 0);
    const wall: HallItem = { id: 'w', kind: 'wall', x: 0, y: 0, w: 200, h: 0, z: 1, payload: {} };

    it('lands a drag on the 20 px snap', () => {
        expect(moveItem(box, 27, -13)).toMatchObject({ x: 20, y: -20 });
    });

    it('keeps a box at least one snap step each way', () => {
        expect(resizeItem(box, -1000, -1000)).toMatchObject({ w: 20, h: 20 });
    });

    it('lets a line point anywhere except back onto its start', () => {
        expect(resizeItem(wall, -600, 100)).toMatchObject({ w: -400, h: 100 });
        expect(resizeItem(wall, -200, 0)).toBe(wall);
    });

    it('draws by z, then by list order', () => {
        const a = { ...box, id: 'a', z: 2 };
        const b = { ...box, id: 'b', z: 0 };
        const c = { ...box, id: 'c', z: 2 };
        expect(drawingOrder([a, b, c]).map((i) => i.id)).toEqual(['b', 'a', 'c']);
    });

    it('draws a personnel frame under every card whatever its z, frames among themselves by z', () => {
        const card = { ...box, id: 'person-1', kind: 'person', z: -5 };
        const high = { ...box, id: 'frame-1', kind: 'frame', z: 9 };
        const low = { ...box, id: 'frame-2', kind: 'frame', z: 1 };
        const zone = { ...box, id: 'zone-1', kind: 'zone', z: 4 };
        expect(drawingOrder([card, high, low, zone]).map((i) => i.id)).toEqual([
            'frame-2',
            'frame-1',
            'person-1',
            'zone-1',
        ]);
    });

    it('brings to the front and sends to the back of everything else', () => {
        const list = [
            { ...box, id: 'a', z: 0 },
            { ...box, id: 'b', z: 3 },
        ];
        expect(restack(list, 'a', 'front').find((i) => i.id === 'a')?.z).toBe(4);
        expect(restack(list, 'b', 'back').find((i) => i.id === 'b')?.z).toBe(-1);
    });

    it('bounds a line drawn backwards as well as a box', () => {
        const back: HallItem = { ...wall, x: 400, w: -500 };
        expect(bounds([box, back])).toEqual({ x: -100, y: 0, w: 500, h: 200 });
        expect(bounds([])).toBeNull();
    });

    it('fits the whole plan in the canvas, centred, and zooms about the centre', () => {
        const view = fitView({ x: 0, y: 0, w: 1000, h: 500 }, 1080, 1080);
        expect(view.scale).toBeCloseTo(1);
        // Room to spare vertically is split above and below.
        expect(view.y).toBeCloseTo(-40 - (1080 - 580) / 2);

        const zoomed = zoomAbout({ x: 0, y: 0, scale: 1 }, 2, 800, 600);
        expect(zoomed).toEqual({ scale: 2, x: 200, y: 150 });
    });

    // The seeded hall's extent (`hall_layout.json`): two rooms side by side.
    const hall = { x: -60, y: -20, w: 2080, h: 2240 };
    const onScreen = (view: { x: number; y: number; scale: number }, box: typeof hall) => ({
        left: (box.x - view.x) * view.scale,
        top: (box.y - view.y) * view.scale,
        right: (box.x + box.w - view.x) * view.scale,
        bottom: (box.y + box.h - view.y) * view.scale,
    });

    it.each([
        [375, 500],
        [320, 480],
        [1440, 800],
    ])('shows the whole drawing at %i × %i, below 20 %% when it must', (width, height) => {
        const view = fitView(hall, width, height);
        const drawn = onScreen(view, hall);

        expect(drawn.left).toBeGreaterThanOrEqual(0);
        expect(drawn.top).toBeGreaterThanOrEqual(0);
        expect(drawn.right).toBeLessThanOrEqual(width + 1e-6);
        expect(drawn.bottom).toBeLessThanOrEqual(height + 1e-6);
    });

    it('lets a camera fitted below 20 % zoom in, and never jumps in on «−»', () => {
        const fitted = fitView(hall, 375, 500);
        expect(fitted.scale).toBeLessThan(MIN_SCALE);

        expect(zoomAbout(fitted, 0.8, 375, 500).scale).toBe(fitted.scale);
        expect(zoomAbout(fitted, 1.25, 375, 500).scale).toBeCloseTo(fitted.scale * 1.25);
        // From the ordinary range the floor is 20 % as before.
        expect(zoomAbout({ x: 0, y: 0, scale: 0.21 }, 0.5, 375, 500).scale).toBe(MIN_SCALE);
    });
});

describe('the tables and the plan', () => {
    const rows = [table(1, 's1_1'), table(2, 's1_2'), table(3, 'p1_1', false)];
    const placed: HallItem = {
        id: 'wp-1',
        kind: 'workplace',
        x: 0,
        y: 0,
        w: 40,
        h: 40,
        z: 2,
        payload: { workplace_id: 1 },
    };
    const planned: HallItem = { ...placed, id: 'wp-2', payload: { planned_code: 'u1' } };

    it('lists the tables that stand nowhere on the plan', () => {
        expect(tablesOffPlan([placed, planned], rows).map((t) => t.code)).toEqual(['s1_2', 'p1_1']);
    });

    it('counts the codes on paper as taken beside the rows', () => {
        expect([...takenCodes([planned], rows)].sort()).toEqual(['p1_1', 's1_1', 's1_2', 'u1']);
    });

    it('puts a table from the list on the plan pointing at its row', () => {
        const item = placeTable(rows[1]!, 33, 47, [placed]);
        expect(item).toMatchObject({
            kind: 'workplace',
            x: 40,
            y: 40,
            payload: { workplace_id: 2 },
        });
        expect(item.id).toBe('workplace-1');
    });
});

describe('pinchView', () => {
    const origin = { x: 100, y: 50, scale: 1 };
    // The plan point under the fingers when they landed, 200 px in and 100 down.
    const anchor = { x: 300, y: 150 };

    it('zooms with the gap between the fingers and keeps the point under them', () => {
        const view = pinchView(origin, anchor, 100, 200, { x: 200, y: 100 });

        expect(view.scale).toBe(2);
        // The anchor is still under the midpoint: x + mid / scale.
        expect(view.x + 200 / view.scale).toBe(anchor.x);
        expect(view.y + 100 / view.scale).toBe(anchor.y);
    });

    it('follows the fingers as they move together', () => {
        const view = pinchView(origin, anchor, 100, 100, { x: 260, y: 100 });

        expect(view.scale).toBe(1);
        expect(view.x).toBe(anchor.x - 260);
    });

    it('stays inside the zoom limits', () => {
        expect(pinchView(origin, anchor, 100, 10_000, { x: 0, y: 0 }).scale).toBe(4);
        expect(pinchView(origin, anchor, 100, 1, { x: 0, y: 0 }).scale).toBe(0.2);
        expect(pinchView(origin, anchor, 0, 50, { x: 0, y: 0 }).scale).toBe(1);
    });
});

describe('the floor plan’s new things («Я-3»)', () => {
    const none: HallItem[] = [];
    const add = (...args: Parameters<typeof makeItem>) => {
        const made = makeItem(...args);
        if (typeof made === 'string') throw new Error(made);
        return made;
    };

    it('adds a room, a window, a door, a zone and each piece of equipment at its own size', () => {
        const room = add('room', 0, 0, none, new Set());
        expect([room.w, room.h, room.payload.material, room.payload.thickness]).toEqual([
            480,
            320,
            'concrete',
            'thick',
        ]);
        const window = add('window', 0, 0, none, new Set());
        expect([window.w, window.h]).toEqual([80, 0]);
        const tunnel = add('fixture', 0, 0, none, new Set(), 'tunnel');
        expect([tunnel.w, tunnel.h, tunnel.payload.kind, tunnel.payload.label]).toEqual([
            40,
            320,
            'tunnel',
            'Тунель',
        ]);
        const column = add('fixture', 0, 0, none, new Set(), 'column');
        expect([column.w, column.h]).toEqual([40, 40]);
        expect(add('door', 0, 0, none, new Set()).payload.swing).toBe('left');
        expect(add('zone', 0, 0, none, new Set()).payload.color).toBe('graphite');
    });

    it('offers six equipment tools and draws a window as a line', () => {
        expect(ADDABLE.filter((tool) => tool.kind === 'fixture').map((tool) => tool.label)).toEqual(
            ['Тунель', 'Стрічка', 'Верстат', 'Колона', 'Шафа', 'Інше'],
        );
        expect(isLine({ id: 'w', kind: 'window', x: 0, y: 0, w: 80, h: 0, z: 0 })).toBe(true);
    });

    it('draws rooms under everything, reads a table’s zone tint and turns a table', () => {
        const room: HallItem = {
            id: 'r',
            kind: 'room',
            x: 0,
            y: 0,
            w: 800,
            h: 800,
            z: 9,
            payload: {},
        };
        const amber: HallItem = {
            id: 'z',
            kind: 'zone',
            x: 0,
            y: 0,
            w: 400,
            h: 400,
            z: 0,
            payload: { label: 'Пайка', color: 'amber' },
        };
        expect(drawingOrder([amber, room]).map((item) => item.id)).toEqual(['r', 'z']);
        expect(zoneColorAt([room, amber], { x: 40, y: 40, w: 80, h: 40 })).toBe('amber');
        expect(zoneColorAt([room, amber], { x: 600, y: 600, w: 80, h: 40 })).toBeNull();
        expect(
            rotateItem({ id: 't', kind: 'workplace', x: 0, y: 0, w: 80, h: 40, z: 0 }),
        ).toMatchObject({ w: 40, h: 80 });
    });
});
