import type { StaffMember } from '@/api/admin.api';
import type { BoardTable, PersonnelItem, PersonnelItemKind } from '@/api/personnel.api';
import {
    formatTime,
    type AttendanceStatus,
} from '@/features/control-panel/sections/director.utils';
import {
    bounds,
    fitView,
    GRID,
    newItemId,
    snap,
    SNAP,
    type HallView,
} from '@/features/hall/hallCodes';
import { daysBeforeISO } from '@/lib/date';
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
/** A table card («И-6d»): up to three people, a one-line note. */
export const PEOPLE_MAX = 3;
export const WORKPLACE_NOTE_MAX = 120;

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
    // A header with the table's name, one person card's slot, the rule's chip.
    workplace: { w: 5 * GRID, h: 5 * GRID },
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

// =============================================================================
// «И-6d»: the table cards and the day plan
// =============================================================================

/** The header a table card keeps above its first slot. */
const SLOT_TOP = GRID;
/** One slot: a person card and the gap under it. */
const SLOT_STEP = SIZES.person.h + SNAP;
/** The chip's line under the last slot. */
const CHIP_H = GRID;

/** Where the n-th person card dropped on a table card stands. */
export function slotFor(table: PersonnelItem, index: number): { x: number; y: number } {
    return {
        x: table.x + Math.round((table.w - SIZES.person.w) / 2),
        y: table.y + SLOT_TOP + index * SLOT_STEP,
    };
}

/** A table card tall enough for this many people (at least one slot). */
export function heightFor(people: number): number {
    return SLOT_TOP + Math.max(1, people) * SLOT_STEP + CHIP_H - SNAP;
}

const peopleOf = (item: PersonnelItem): number[] => item.payload.people ?? [];

/**
 * A person card let go on the board: the table rule follows the drop.
 *
 * Dropped on a table card that has room, the person joins its `people` and
 * the card snaps into the next slot; a table that had a post rule becomes a
 * table for named people, since a drop names one. Dragged off the table he was
 * on, he leaves its `people`. A nudge inside his own table changes nothing.
 * The rule is the card's data from here on: moving the TABLE card afterwards
 * never changes it.
 */
export function dropPerson(items: readonly PersonnelItem[], moved: PersonnelItem): PersonnelItem[] {
    const workerId = moved.payload.worker_id;
    const replaced = () => items.map((item) => (item.id === moved.id ? moved : item));
    if (moved.kind !== 'person' || typeof workerId !== 'number') return replaced();
    const tables = items.filter((item) => item.kind === 'workplace');
    const before = tables.find((table) => peopleOf(table).includes(workerId));
    const target = tables.filter((table) => insideFrame(table, moved)).sort((a, b) => b.z - a.z)[0];
    if (target !== undefined && target.id === before?.id) return replaced();

    const joins = target !== undefined && peopleOf(target).length < PEOPLE_MAX;
    let placed = moved;
    const next = items.map((item) => {
        if (item.id === before?.id) {
            return {
                ...item,
                payload: {
                    ...item.payload,
                    people: peopleOf(item).filter((id) => id !== workerId),
                },
            };
        }
        if (joins && item.id === target.id) {
            const people = [...peopleOf(item), workerId];
            placed = {
                ...moved,
                ...slotFor(item, people.length - 1),
                z: Math.max(moved.z, item.z + 1),
            };
            return {
                ...item,
                h: Math.max(item.h, heightFor(people.length)),
                payload: { ...item.payload, people, posts: [] },
            };
        }
        return item;
    });
    return next.map((item) => (item.id === moved.id ? placed : item));
}

/**
 * A table card changed: the drawing follows its data.
 *
 * A person card standing in the card whose worker has just left its `people`
 * (the inspector removed him, or switched the table to posts or to anybody)
 * moves out, into a column beside the card — kept on the board, not deleted,
 * so the plan still shows him without a table. A worker who has just joined
 * (named in the inspector, or the people list brought back by switching to
 * «Люди…» again) has his card, when the board holds one, snapped into his
 * slot, the way a drop puts it. Only those who left or joined move: dragging
 * the table card over somebody else's card moves nobody.
 */
export function settleTable(
    items: readonly PersonnelItem[],
    table: PersonnelItem,
): PersonnelItem[] {
    const before = items.find((item) => item.id === table.id);
    if (table.kind !== 'workplace' || !before) {
        return items.map((item) => (item.id === table.id ? table : item));
    }
    const now = peopleOf(table);
    const was = new Set(peopleOf(before));
    const left = new Set([...was].filter((id) => !now.includes(id)));
    const joined = new Set(now.filter((id) => !was.has(id)));
    const settled =
        joined.size > 0 ? { ...table, h: Math.max(table.h, heightFor(now.length)) } : table;
    if (left.size === 0 && joined.size === 0) {
        return items.map((item) => (item.id === table.id ? settled : item));
    }
    let moved = 0;
    return items.map((item) => {
        if (item.id === table.id) return settled;
        const workerId = item.payload.worker_id;
        if (item.kind !== 'person' || typeof workerId !== 'number') return item;
        if (left.has(workerId) && insideFrame(settled, item)) {
            const at = { x: settled.x + settled.w + SNAP, y: settled.y + moved * SLOT_STEP };
            moved += 1;
            return { ...item, ...at };
        }
        if (joined.has(workerId)) {
            return {
                ...item,
                ...slotFor(settled, now.indexOf(workerId)),
                z: Math.max(item.z, settled.z + 1),
            };
        }
        return item;
    });
}

/** The rule a table card states, in the words of its chip. */
export function ruleChip(
    item: PersonnelItem,
    nameOf: (workerId: number) => string | undefined,
    postLabel: (code: string) => string,
): string {
    const people = peopleOf(item);
    if (people.length > 0) {
        return `Закріплено: ${people.map((id) => nameOf(id) ?? `№${id}`).join(', ')}`;
    }
    const posts = item.payload.posts ?? [];
    if (posts.length > 0) return `Лише: ${posts.map(postLabel).join(', ')}`;
    return 'Будь-хто';
}

/** Which table every person is planned at: worker id → the table card. */
export function seatedAt(items: readonly PersonnelItem[]): Map<number, PersonnelItem> {
    const seats = new Map<number, PersonnelItem>();
    for (const item of items) {
        if (item.kind !== 'workplace') continue;
        for (const id of peopleOf(item)) seats.set(id, item);
    }
    return seats;
}

/** A table card for one table, at a point, with nobody on it yet. */
export function makeWorkplace(
    tableId: number,
    x: number,
    y: number,
    items: readonly PersonnelItem[],
): PersonnelItem {
    return {
        id: newItemId('workplace', items),
        kind: 'workplace',
        x: snap(x),
        y: snap(y),
        ...SIZES.workplace,
        // Under the person cards, which snap into it; above the frames, which
        // `drawingOrder` keeps at the bottom whatever their `z`.
        z: Math.min(0, ...items.map((item) => item.z)) - 1,
        payload: { workplace_id: tableId, people: [], posts: [], note: null },
    };
}

/**
 * How far apart the hall's tables stand on the board. A hall table is one
 * 40 px cell and its neighbour the next cell; a board card is five cells
 * square, so the hall's layout is spread six times — a cell of air between
 * two neighbours.
 */
export const HALL_SPREAD = 6;

/**
 * «Взяти столи з плану залу»: a card for every table that is on and not on
 * the board yet, where the hall plan puts it, spread to the board's scale and
 * set to the right of whatever the board already holds. A table the hall does
 * not place goes in a row under them, in the floor's own order.
 */
export function cardsFromHall(
    tables: readonly BoardTable[],
    items: readonly PersonnelItem[],
): PersonnelItem[] {
    const onBoard = new Set(
        items.filter((item) => item.kind === 'workplace').map((item) => item.payload.workplace_id),
    );
    const wanted = tables.filter((table) => table.is_active && !onBoard.has(table.id));
    if (wanted.length === 0) return [];
    const right =
        items.length > 0 ? Math.max(...items.map((item) => item.x + item.w)) + 2 * GRID : 0;
    const top = items.length > 0 ? Math.min(...items.map((item) => item.y)) : 0;
    const made: PersonnelItem[] = [];
    let bottom = top;
    for (const table of wanted) {
        if (!table.hall) continue;
        const card = makeWorkplace(
            table.id,
            right + table.hall.x * HALL_SPREAD,
            top + table.hall.y * HALL_SPREAD,
            [...items, ...made],
        );
        made.push(card);
        bottom = Math.max(bottom, card.y + card.h);
    }
    const rowY = made.length > 0 ? bottom + 2 * GRID : top;
    wanted
        .filter((table) => !table.hall)
        .forEach((table, column) => {
            made.push(
                makeWorkplace(table.id, right + column * (SIZES.workplace.w + GRID), rowY, [
                    ...items,
                    ...made,
                ]),
            );
        });
    return made;
}

/** «Розставлено N з M; без стола: K» over the people the picker offers. */
export function rosterCounts(
    roster: readonly StaffMember[],
    items: readonly PersonnelItem[],
): { placed: number; total: number; without: number } {
    const seats = seatedAt(items);
    const people = roster.filter((worker) => !worker.is_external && !worker.is_hidden);
    const placed = people.filter((worker) => seats.has(worker.id)).length;
    return { placed, total: people.length, without: people.length - placed };
}

/** The strip's days: today and the seven after it. */
export function stripDays(today: string): string[] {
    return Array.from({ length: 8 }, (_, n) => daysBeforeISO(today, -n));
}

const WEEKDAYS = ['Нд', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'];

/** «Сьогодні», «Завтра», or «Пт 17.10» — a day as the strip names it. */
export function dayLabel(day: string, today: string): string {
    if (day === today) return 'Сьогодні';
    if (day === daysBeforeISO(today, -1)) return 'Завтра';
    const [y, m, d] = day.split('-').map(Number);
    if (!y || !m || !d) return day;
    const weekday = WEEKDAYS[new Date(Date.UTC(y, m - 1, d, 12)).getUTCDay()] ?? '';
    return `${weekday} ${String(d).padStart(2, '0')}.${String(m).padStart(2, '0')}`;
}

/** «17.10.2026», for the confirms. */
export function dayWords(day: string): string {
    const [y, m, d] = day.split('-');
    return y && m && d ? `${d}.${m}.${y}` : day;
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
    /** The table card he is planned at that day («И-6d»), or null: drawn grey. */
    seat: PersonnelItem | null;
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
    const seats = seatedAt(items);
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
        group.people.push({
            worker,
            placed: placed.has(worker.id),
            seat: seats.get(worker.id) ?? null,
        });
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

/**
 * The camera a day opens with: the whole board in the frame, but never
 * magnified past life size — a lone card fitted to a wide frame used to come
 * up at three times its size. Below 100 % it is the plain fit.
 */
export function fitAtMost(
    items: readonly PersonnelItem[],
    width: number,
    height: number,
): HallView {
    const box = bounds(items);
    const fit = fitView(box, width, height);
    if (!box || fit.scale <= 1) return fit;
    return {
        x: box.x + box.w / 2 - width / 2,
        y: box.y + box.h / 2 - height / 2,
        scale: 1,
    };
}
