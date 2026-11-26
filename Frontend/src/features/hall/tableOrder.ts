/**
 * The order every list of tables is drawn in: the scheme's («Я-19», plan P-161 D5).
 *
 * The frontend twin of `Backend/core/table_order.py`, rule for rule: zones in
 * the order the eye meets them on the hall's scheme — top to bottom, then left
 * to right — and inside a zone the natural order of the code, so `a1_2` stands
 * before `a1_10`. The zone is the one the table stands in (its centre, the
 * topmost zone), never the letter of its code. Tables on the scheme outside
 * every zone come after the zones, tables the scheme does not place come last,
 * each group in code order. `display_order` is dead and no screen reads it.
 */
import type { HallItem } from '@/api/production.api';

type Rank = readonly [number, number, number, number];

const NO_ZONE = 1;
const OFF_SCHEME = 2;

/** A code split into text and numbers, so `a1_2` sorts before `a1_10`. */
export function naturalKey(code: string): (string | number)[] {
    return (code || '')
        .split(/(\d+)/)
        .filter((part) => part !== '')
        .map((part) => (/^\d+$/.test(part) ? Number(part) : part));
}

/** Compare two codes the way `natural_key` sorts them on the server. */
export function compareCodes(a: string, b: string): number {
    const left = naturalKey(a);
    const right = naturalKey(b);
    for (let i = 0; i < Math.min(left.length, right.length); i += 1) {
        const x = left[i] ?? '';
        const y = right[i] ?? '';
        if (typeof x !== typeof y) return typeof x === 'string' ? -1 : 1;
        if (x < y) return -1;
        if (x > y) return 1;
    }
    return left.length - right.length;
}

function centreIn(zone: HallItem, box: HallItem): boolean {
    const cx = box.x + box.w / 2;
    const cy = box.y + box.h / 2;
    return zone.x <= cx && cx <= zone.x + zone.w && zone.y <= cy && cy <= zone.y + zone.h;
}

/** Every table the scheme places, by workplace id: where its zone falls in reading order. */
export function schemeRanks(items: readonly HallItem[]): Map<number, Rank> {
    const zones = items
        .map((item, index) => ({ item, index }))
        .filter(({ item }) => item.kind === 'zone');
    const ranks = new Map<number, Rank>();
    for (const item of items) {
        if (item.kind !== 'workplace') continue;
        const id = item.payload.workplace_id;
        if (typeof id !== 'number') continue;
        let best: { z: number; index: number; zone: HallItem } | null = null;
        for (const { item: zone, index } of zones) {
            if (!centreIn(zone, item)) continue;
            if (best === null || zone.z > best.z || (zone.z === best.z && index >= best.index)) {
                best = { z: zone.z, index, zone };
            }
        }
        ranks.set(id, best ? [0, best.zone.y, best.zone.x, best.index] : [NO_ZONE, 0, 0, 0]);
    }
    return ranks;
}

/** The rows in the scheme's order: zone by zone, then outside every zone, then off it. */
export function orderTables<T extends { id: number; code: string }>(
    rows: readonly T[],
    items: readonly HallItem[],
): T[] {
    const ranks = schemeRanks(items);
    const off: Rank = [OFF_SCHEME, 0, 0, 0];
    return [...rows].sort((a, b) => {
        const ra = ranks.get(a.id) ?? off;
        const rb = ranks.get(b.id) ?? off;
        for (let i = 0; i < 4; i += 1) {
            const d = (ra[i] ?? 0) - (rb[i] ?? 0);
            if (d !== 0) return d;
        }
        return compareCodes(a.code, b.code) || a.id - b.id;
    });
}
