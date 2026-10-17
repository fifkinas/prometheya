import type { HallItem } from '@/api/production.api';
import type { BoardTable, LiveSeat, PersonnelItem } from '@/api/personnel.api';
import type { HallTable } from '@/features/hall/HallCanvas';
import { newItemId } from '@/features/hall/hallCodes';

/**
 * The plan over the hall's scheme («Я-1», 17.10.2026). No React here.
 *
 * The scheme (the `hall` document) lies under every plan, and a table on it
 * IS the plan's card for that table: nothing is «taken» from the hall. The
 * plan's document keeps per table only the assignment — the `workplace` item
 * with `people`, `posts` and `note` — made the first time somebody drops a
 * person on the table or edits it. Its box is always the scheme's: drawn from
 * the scheme here, written from the scheme by the server on every save.
 */

/** Which mode «Розподіл» is in («Я-2»): seating people, or drawing the hall. */
export type BoardMode = 'people' | 'scheme';

/** The key the mode is remembered under, beside the panel's own tab. */
export const BOARD_MODE_KEY = 'personnel_board_mode';

/** `?mode=scheme` in the address, or null. */
export function modeFromAddress(search: string): BoardMode | null {
    const mode = new URLSearchParams(search).get('mode');
    return mode === 'scheme' || mode === 'people' ? mode : null;
}

/** The plan as the board draws it over the scheme. */
export interface SchemeView {
    /** The stored items with every card on the scheme at its box, and a card for every other table. */
    items: PersonnelItem[];
    /** Cards made from the scheme and not stored: they go once nothing is on them. */
    virtual: ReadonlySet<string>;
    /** Cards whose table stands on the scheme: picked, never dragged. */
    pinned: ReadonlySet<string>;
    /** Stored cards whose table has left the scheme: they keep their box and their people. */
    offScheme: PersonnelItem[];
    /** Person cards seated on a pinned table: drawn on the table, not as cards. */
    hidden: ReadonlySet<string>;
    /** A card for a table still on paper → the scheme's stub. */
    stubs: ReadonlyMap<string, HallItem>;
}

const emptyRule = (item: PersonnelItem) =>
    (item.payload.people ?? []).length === 0 &&
    (item.payload.posts ?? []).length === 0 &&
    !item.payload.note?.trim();

/** The id a scheme table's card takes until it is stored: stable across renders. */
function virtualId(hall: HallItem, taken: ReadonlySet<string>, made: readonly PersonnelItem[]) {
    const wid = hall.payload.workplace_id;
    const wanted = typeof wid === 'number' ? `table-${wid}` : `stub-${hall.payload.planned_code}`;
    if (!taken.has(wanted)) return wanted;
    return newItemId('workplace', made);
}

/** The plan's items over the scheme: every table on it a card, at its box. */
export function overScheme(
    stored: readonly PersonnelItem[],
    scheme: readonly HallItem[],
): SchemeView {
    const byId = new Map<number, HallItem>();
    const byCode = new Map<string, HallItem>();
    for (const item of scheme) {
        if (item.kind !== 'workplace') continue;
        const wid = item.payload.workplace_id;
        if (typeof wid === 'number') byId.set(wid, item);
        else if (item.payload.planned_code) byCode.set(item.payload.planned_code, item);
    }

    const pinned = new Set<string>();
    const stubs = new Map<string, HallItem>();
    const offScheme: PersonnelItem[] = [];
    const coveredIds = new Set<number>();
    const coveredCodes = new Set<string>();
    const items = stored.map((item) => {
        if (item.kind !== 'workplace') return item;
        const wid = item.payload.workplace_id;
        const code = item.payload.planned_code;
        if (typeof wid === 'number') coveredIds.add(wid);
        if (code) coveredCodes.add(code);
        const hall = typeof wid === 'number' ? byId.get(wid) : code ? byCode.get(code) : undefined;
        if (!hall) {
            offScheme.push(item);
            return item;
        }
        pinned.add(item.id);
        if (code) stubs.set(item.id, hall);
        return { ...item, x: hall.x, y: hall.y, w: hall.w, h: hall.h };
    });

    const taken = new Set(items.map((item) => item.id));
    // Under the person cards, which are drawn over a table; above the frames,
    // which `drawingOrder` keeps at the bottom whatever their `z`.
    const z = Math.min(0, ...stored.map((item) => item.z)) - 1;
    const virtual = new Set<string>();
    const made: PersonnelItem[] = [...items];
    for (const hall of scheme) {
        if (hall.kind !== 'workplace') continue;
        const wid = hall.payload.workplace_id;
        const code = hall.payload.planned_code;
        if (typeof wid === 'number' ? coveredIds.has(wid) : !code || coveredCodes.has(code)) {
            continue;
        }
        const id = virtualId(hall, taken, made);
        taken.add(id);
        const card: PersonnelItem = {
            id,
            kind: 'workplace',
            x: hall.x,
            y: hall.y,
            w: hall.w,
            h: hall.h,
            z,
            payload: {
                ...(typeof wid === 'number' ? { workplace_id: wid } : { planned_code: code }),
                people: [],
                posts: [],
                note: null,
            },
        };
        made.push(card);
        virtual.add(id);
        pinned.add(id);
        if (code) stubs.set(id, hall);
    }

    const seated = new Set<number>();
    for (const item of made) {
        if (item.kind === 'workplace' && pinned.has(item.id)) {
            for (const id of item.payload.people ?? []) seated.add(id);
        }
    }
    const hidden = new Set<string>();
    for (const item of made) {
        const wid = item.payload.worker_id;
        if (item.kind === 'person' && typeof wid === 'number' && seated.has(wid)) {
            hidden.add(item.id);
        }
    }
    return { items: made, virtual, pinned, offScheme, hidden, stubs };
}

/**
 * What the plan's document stores of the items on screen: a card on the
 * scheme that says nothing (no people, no posts, no note) is the scheme's
 * own card and is not stored — the plan keeps assignments, not tables.
 */
export function toStored(
    items: readonly PersonnelItem[],
    view: Pick<SchemeView, 'pinned'>,
): PersonnelItem[] {
    return items.filter(
        (item) => !(item.kind === 'workplace' && view.pinned.has(item.id) && emptyRule(item)),
    );
}

/** A card cleared of its rule: what «Прибрати» does to a table on the scheme. */
export function clearedCard(item: PersonnelItem): PersonnelItem {
    return { ...item, payload: { ...item.payload, people: [], posts: [], note: null } };
}

/**
 * A card for a table on paper whose table has since been created
 * («Створити стіл»): re-keyed to the row by its code, the code dropped.
 * Null when no card needs it. A card is left alone while the scheme still holds the stub (the
 * scheme is not saved yet) or another card already names the row.
 */
export function rekeyStubs(
    stored: readonly PersonnelItem[],
    tables: readonly BoardTable[],
    scheme: readonly HallItem[],
): PersonnelItem[] | null {
    const stubCodes = new Set(
        scheme
            .filter((item) => item.kind === 'workplace' && item.payload.planned_code)
            .map((item) => item.payload.planned_code),
    );
    const byCode = new Map(tables.map((table) => [table.code, table]));
    const named = new Set(
        stored
            .filter((item) => item.kind === 'workplace')
            .map((item) => item.payload.workplace_id)
            .filter((id): id is number => typeof id === 'number'),
    );
    let changed = false;
    const next = stored.map((item) => {
        const code = item.payload.planned_code;
        if (item.kind !== 'workplace' || !code || stubCodes.has(code)) return item;
        const table = byCode.get(code);
        if (!table || named.has(table.id)) return item;
        named.add(table.id);
        changed = true;
        const payload = { ...item.payload, workplace_id: table.id };
        delete payload.planned_code;
        return { ...item, payload };
    });
    return changed ? next : null;
}

/** The scheme's tables as its shapes read them: the row, and who sits there now. */
export function hallTables(
    tables: readonly BoardTable[],
    live: Readonly<Record<string, LiveSeat>> | undefined,
): Map<number, HallTable> {
    return new Map(
        tables.map((table) => [
            table.id,
            {
                code: table.code,
                label_uk: table.label_uk,
                station_kind: table.station_kind,
                is_active: table.is_active,
                binding: live?.[String(table.id)] ?? null,
            },
        ]),
    );
}

/** «Поза схемою: 2 — Пайка 1_1, Пайка 1_2», or null when every card stands on the scheme. */
export function offSchemeLine(
    off: readonly PersonnelItem[],
    labelOf: (item: PersonnelItem) => string,
): string | null {
    if (off.length === 0) return null;
    return `Поза схемою: ${off.length} — ${off.map(labelOf).join(', ')}`;
}
