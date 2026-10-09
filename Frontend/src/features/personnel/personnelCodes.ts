import type { StaffMember } from '@/api/admin.api';
import type { PersonnelItem, PersonnelItemKind } from '@/api/personnel.api';
import { GRID, newItemId, snap } from '@/features/hall/hallCodes';
import { compareWorkers } from '@/lib/roles';

/**
 * The personnel board's arithmetic («И-6»): sizes, new items, the picker's
 * list, the table's edits. No React here, so each rule is a function a test
 * can call.
 *
 * The caps mirror `canvas_service` word for word; the server refuses past
 * them with its own sentence, and the inspector stops the hand before that.
 */

export const TEXT_MAX = 2000;
export const LABEL_MAX = 60;
export const TABLE_MAX_ROWS = 20;
export const TABLE_MAX_COLS = 10;
export const CELL_MAX = 200;

/** The table caps as the server words them. */
export const TABLE_CAPS = 'Таблиця — до 20 рядків і 10 стовпців, комірка до 200 знаків';

/**
 * Where a new item lands, in grid cells. A person card is four cells by two:
 * a face, a short name and a post at arm's length, and twenty of them in a
 * column still fit a monitor at the default zoom.
 */
export const SIZES: Readonly<Record<PersonnelItemKind, { w: number; h: number }>> = {
    person: { w: 4 * GRID, h: 2 * GRID },
    text: { w: 6 * GRID, h: 3 * GRID },
    table: { w: 8 * GRID, h: 4 * GRID },
    frame: { w: 12 * GRID, h: 8 * GRID },
};

const topZ = (items: readonly PersonnelItem[]) => Math.max(0, ...items.map((item) => item.z)) + 1;

/** The top-left corner that centres an item of this kind on a point, on the snap. */
function cornerFor(kind: PersonnelItemKind, x: number, y: number) {
    const size = SIZES[kind];
    return { x: snap(x - size.w / 2), y: snap(y - size.h / 2), ...size };
}

/** A worker's card, centred on the point and above everything already there. */
export function placePerson(
    workerId: number,
    x: number,
    y: number,
    items: readonly PersonnelItem[],
): PersonnelItem {
    return {
        id: newItemId('person', items),
        kind: 'person',
        ...cornerFor('person', x, y),
        z: topZ(items),
        payload: { worker_id: workerId },
    };
}

export const NEW_TEXT = 'Новий текст';

export function makeText(x: number, y: number, items: readonly PersonnelItem[]): PersonnelItem {
    return {
        id: newItemId('text', items),
        kind: 'text',
        ...cornerFor('text', x, y),
        z: topZ(items),
        payload: { text: NEW_TEXT },
    };
}

/** Three rows of three empty cells: the smallest grid that reads as a table. */
export function makeTable(x: number, y: number, items: readonly PersonnelItem[]): PersonnelItem {
    return {
        id: newItemId('table', items),
        kind: 'table',
        ...cornerFor('table', x, y),
        z: topZ(items),
        payload: {
            rows: [
                ['', '', ''],
                ['', '', ''],
                ['', '', ''],
            ],
        },
    };
}

/** The worker ids that already have a card. */
export function placedIds(items: readonly PersonnelItem[]): Set<number> {
    const ids = new Set<number>();
    for (const item of items) {
        if (item.kind === 'person' && typeof item.payload.worker_id === 'number') {
            ids.add(item.payload.worker_id);
        }
    }
    return ids;
}

export interface PickerPerson {
    worker: StaffMember;
    /** Already on the board: shown muted, never offered twice. */
    placed: boolean;
}

export interface PickerGroup {
    label: string;
    people: PickerPerson[];
}

/**
 * Who «Додати людину» offers, by post, in the roster's own order.
 *
 * An outside partner is not a plant worker and the server refuses his card; a
 * person hidden from every roster is hidden here too. Somebody already on the
 * board stays in the list, muted, so the director sees he is placed rather
 * than wondering where he went. The search matches any part of the name,
 * which is the surname for everybody who types one.
 */
export function pickerGroups(
    roster: readonly StaffMember[],
    items: readonly PersonnelItem[],
    postLabel: (code: string) => string,
    query = '',
): PickerGroup[] {
    const placed = placedIds(items);
    const needle = query.trim().toLocaleLowerCase('uk');
    const people = roster
        .filter((worker) => !worker.is_external && !worker.is_hidden)
        .filter((worker) => !needle || worker.full_name.toLocaleLowerCase('uk').includes(needle))
        .slice()
        .sort(compareWorkers);
    const groups: PickerGroup[] = [];
    const byLabel = new Map<string, PickerGroup>();
    for (const worker of people) {
        const label = postLabel(worker.specialization);
        let group = byLabel.get(label);
        if (!group) {
            group = { label, people: [] };
            byLabel.set(label, group);
            groups.push(group);
        }
        group.people.push({ worker, placed: placed.has(worker.id) });
    }
    return groups;
}

/** One cell written, the grid otherwise untouched. */
export function setCell(rows: readonly string[][], row: number, col: number, value: string) {
    return rows.map((cells, r) =>
        r === row ? cells.map((cell, c) => (c === col ? value.slice(0, CELL_MAX) : cell)) : cells,
    );
}

const widthOf = (rows: readonly string[][]) => rows[0]?.length ?? 1;

export const canAddRow = (rows: readonly string[][]) => rows.length < TABLE_MAX_ROWS;
export const canAddColumn = (rows: readonly string[][]) => widthOf(rows) < TABLE_MAX_COLS;
export const canRemoveRow = (rows: readonly string[][]) => rows.length > 1;
export const canRemoveColumn = (rows: readonly string[][]) => widthOf(rows) > 1;

export function addRow(rows: readonly string[][]): string[][] {
    if (!canAddRow(rows)) return rows.map((cells) => [...cells]);
    return [...rows.map((cells) => [...cells]), Array.from({ length: widthOf(rows) }, () => '')];
}

export function addColumn(rows: readonly string[][]): string[][] {
    if (!canAddColumn(rows)) return rows.map((cells) => [...cells]);
    return rows.map((cells) => [...cells, '']);
}

/** The last row goes; a table keeps at least one. */
export function removeRow(rows: readonly string[][]): string[][] {
    if (!canRemoveRow(rows)) return rows.map((cells) => [...cells]);
    return rows.slice(0, -1).map((cells) => [...cells]);
}

/** The last column goes; a table keeps at least one. */
export function removeColumn(rows: readonly string[][]): string[][] {
    if (!canRemoveColumn(rows)) return rows.map((cells) => [...cells]);
    return rows.map((cells) => cells.slice(0, -1));
}
