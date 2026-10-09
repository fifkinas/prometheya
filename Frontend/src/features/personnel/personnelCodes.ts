import type { StaffMember } from '@/api/admin.api';
import type { PersonnelItem, PersonnelItemKind } from '@/api/personnel.api';
import {
    formatTime,
    type AttendanceStatus,
} from '@/features/control-panel/sections/director.utils';
import { GRID, newItemId, snap, SNAP } from '@/features/hall/hallCodes';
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

export const NEW_FRAME = 'Нова рамка';

/**
 * A frame goes under everything already on the board: it groups the cards
 * dragged into it and is never drawn over them (`drawingOrder` keeps frames
 * at the bottom whatever their `z`; the low `z` only orders frames among
 * themselves).
 */
export function makeFrame(x: number, y: number, items: readonly PersonnelItem[]): PersonnelItem {
    return {
        id: newItemId('frame', items),
        kind: 'frame',
        ...cornerFor('frame', x, y),
        z: Math.min(0, ...items.map((item) => item.z)) - 1,
        payload: { label: NEW_FRAME },
    };
}

/** True when the item's centre lies inside the frame, its border included. */
export function insideFrame(frame: PersonnelItem, item: PersonnelItem): boolean {
    const cx = item.x + item.w / 2;
    const cy = item.y + item.h / 2;
    return cx >= frame.x && cx <= frame.x + frame.w && cy >= frame.y && cy <= frame.y + frame.h;
}

/**
 * «У рамці: N» for every frame: the person cards whose centre lies inside it.
 *
 * Counted on every change and never stored, so a card dragged across a border
 * moves the number at once. A card inside two overlapping frames counts in
 * both — it stands in both groups as drawn.
 */
export function frameCounts(items: readonly PersonnelItem[]): Map<string, number> {
    const people = items.filter((item) => item.kind === 'person');
    const counts = new Map<string, number>();
    for (const frame of items) {
        if (frame.kind !== 'frame') continue;
        counts.set(frame.id, people.filter((person) => insideFrame(frame, person)).length);
    }
    return counts;
}

/**
 * Where the next card goes once a frame is picked: the frame's first place,
 * under its name. The page then stacks the next ones beneath it, so a brigade
 * picked with the frame selected lands inside the frame as a column.
 */
export function firstPlaceIn(frame: PersonnelItem): { x: number; y: number } {
    return {
        x: frame.x + SNAP + SIZES.person.w / 2,
        y: frame.y + GRID + SIZES.person.h / 2,
    };
}

/** One person's mark for today as the card says it, and the dot's colour. */
export interface AttendanceLine {
    text: string;
    dot: string;
    /** From a shift still in draft: shown only while «Показати чернетки» is on. */
    preliminary: boolean;
}

/**
 * The card's line under the post: here with the hours so far, away with the
 * reason, or not marked yet. The words and the colours are the roster's
 * («Персонал та явка»), so one person reads the same on both screens; only
 * «Без відмітки» differs from the roster's «Не починав», because the board
 * is read before a shift as often as during one.
 */
export function attendanceLine(status: AttendanceStatus, isManagement = false): AttendanceLine {
    const preliminary = status.isPreliminary;
    if (status.kind === 'present') {
        const worked = status.hours > 0 || status.minutes > 0;
        return {
            text: worked ? `На зміні · ${formatTime(status.hours, status.minutes)}` : 'На зміні',
            dot: status.isStandard ? 'bg-success' : 'bg-accent',
            preliminary,
        };
    }
    if (status.kind === 'absent') {
        return {
            text: status.reason?.label ?? 'Прогул',
            dot: status.reason?.dot ?? 'bg-danger',
            preliminary,
        };
    }
    return {
        text: isManagement ? 'Не потребує відмітки' : 'Без відмітки',
        dot: 'bg-line-strong',
        preliminary: false,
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
