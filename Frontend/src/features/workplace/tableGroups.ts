import type { MyTables, TakeableTable } from '@/api/authService';
import type { HallItem, WorkplaceWithBinding } from '@/api/production.api';
import { zoneAt } from '@/features/hall/hallCodes';

/**
 * The cabinet's table list, in zones («П-10», 26.09.2026).
 *
 * A zone of forty benches is what the welding hall is, so the list is not one
 * column: the tables are grouped by the zone the hall plan stands them in,
 * the person's own zone first and open, the others below and folded — never
 * hidden, because a table is open to everyone until a foreman narrows it
 * («О-4»). Inside a zone, the free tables this person may take come first,
 * then the occupied ones (taking one asks, naming the person), then the ones
 * the foreman closed to this post.
 */

export interface TableGroup {
    /** Stable across polls: the zone item's id, or `off-plan` / `all`. */
    key: string;
    title: string;
    letter: string | null;
    /** The person's own zone: first, and open. */
    home: boolean;
    tables: TakeableTable[];
    free: number;
}

export const OFF_PLAN = 'Поза схемою';
export const ALL_TABLES = 'Столи';

/** Free and allowed, then occupied and allowed, then refused. */
function rank(table: TakeableTable): number {
    if (!table.may_take) return 2;
    return table.occupant ? 1 : 0;
}

const byRank = (a: TakeableTable, b: TakeableTable) => rank(a) - rank(b);

export const isFree = (table: TakeableTable) => table.may_take && table.occupant === null;

function tableItems(items: readonly HallItem[]): Map<number, HallItem> {
    const placed = new Map<number, HallItem>();
    for (const item of items) {
        const id = item.payload.workplace_id;
        if (item.kind === 'workplace' && typeof id === 'number') placed.set(id, item);
    }
    return placed;
}

/** The zones in plan order: top to bottom, then left to right, as the hall is read. */
function zonesInOrder(items: readonly HallItem[]): HallItem[] {
    return items.filter((item) => item.kind === 'zone').sort((a, b) => a.y - b.y || a.x - b.x);
}

/**
 * Every table a person could pick, grouped. Switched-off tables are left out:
 * a table that refuses every bind is not a place to pick, and the plan still
 * draws it grey.
 */
export function groupTables(data: MyTables): TableGroup[] {
    const active = data.tables.filter((table) => table.is_active);
    const make = (
        key: string,
        title: string,
        letter: string | null,
        tables: TakeableTable[],
    ): TableGroup => ({
        key,
        title,
        letter,
        home: letter !== null && letter === data.home_letter,
        tables: [...tables].sort(byRank),
        free: tables.filter(isFree).length,
    });

    if (!data.plan) return active.length ? [make('all', ALL_TABLES, null, active)] : [];

    const items = data.plan.items;
    const placed = tableItems(items);
    const inZone = new Map<string, TakeableTable[]>();
    const loose: TakeableTable[] = [];
    for (const table of active) {
        const item = placed.get(table.id);
        const zone = item ? zoneAt(items, item.x + item.w / 2, item.y + item.h / 2) : null;
        if (!zone) {
            loose.push(table);
            continue;
        }
        inZone.set(zone.id, [...(inZone.get(zone.id) ?? []), table]);
    }

    const groups = zonesInOrder(items)
        .filter((zone) => inZone.has(zone.id))
        .map((zone) =>
            make(
                zone.id,
                zone.payload.label ?? 'Ділянка',
                zone.payload.letter ?? null,
                inZone.get(zone.id) ?? [],
            ),
        );
    // Stable sort: the home zone rises, the rest keep the plan's order.
    groups.sort((a, b) => Number(b.home) - Number(a.home));
    if (loose.length) groups.push(make('off-plan', OFF_PLAN, null, loose));
    return groups;
}

/** The search: code or name, any case. Answers one flat list in the list's own order. */
export function searchTables(groups: readonly TableGroup[], query: string): TakeableTable[] {
    const needle = query.trim().toLowerCase();
    if (!needle) return [];
    return groups
        .flatMap((group) => group.tables)
        .filter(
            (table) =>
                table.code.toLowerCase().includes(needle) ||
                table.label_uk.toLowerCase().includes(needle),
        );
}

/**
 * A row of the list as the hall canvas draws a table. The canvas was built for
 * the panel's read; the phone's carries no printer and no payroll number, and
 * the canvas reads neither.
 */
export function asCanvasTable(table: TakeableTable): WorkplaceWithBinding {
    return {
        id: table.id,
        code: table.code,
        station_kind: table.station_kind,
        label_uk: table.label_uk,
        is_active: table.is_active,
        first_on_at: null,
        can_delete: false,
        allowed_posts: null,
        binding: table.occupant
            ? {
                  seat_id: table.occupant.seat_id,
                  worker_id: table.occupant.worker_id,
                  full_name: table.occupant.full_name,
                  post_label: null,
                  photo_version: null,
                  bound_at: table.occupant.bound_at ?? '',
              }
            : null,
        printer_id: null,
        printer_label: null,
    };
}
