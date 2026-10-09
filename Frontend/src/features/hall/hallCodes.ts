import type {
    HallItem,
    HallItemKind,
    StationKind,
    WorkplaceWithBinding,
} from '@/api/production.api';

/**
 * The hall plan's arithmetic («О-5»): grid, codes, geometry. No React here, so
 * every rule the constructor applies is a function a test can call.
 */

/** One cell of the owner's workbook: the plan's unit of distance. */
export const GRID = 40;
/** What a drag lands on. Half a cell, so a table can sit between two others. */
export const SNAP = 20;

export const snap = (value: number): number => Math.round(value / SNAP) * SNAP;

/**
 * What every drawing on this canvas shares — the hall's items and the
 * personnel board's («И-6»). The geometry below reads nothing else, so one
 * camera, one drag and one resize serve both documents.
 */
export interface CanvasItem {
    id: string;
    kind: string;
    x: number;
    y: number;
    w: number;
    h: number;
    z: number;
}

const LINE_KINDS: ReadonlySet<string> = new Set<HallItemKind>(['wall', 'door']);

/** Walls and doors are lines from (x, y) to (x + w, y + h); everything else is a box. */
export const isLine = (item: CanvasItem): boolean => LINE_KINDS.has(item.kind);

/**
 * The stage a zone's letter implies for a new table (О-3's letters). Only the
 * four stages a table can scan: a packing or tunnel table is created without
 * one, and its kind is set on «Столи» the day it gets a scanner.
 */
export const LETTER_KINDS: Readonly<Record<string, StationKind>> = {
    a: 'assembly',
    w: 'welding',
    s: 'soldering',
    t: 'testing',
};

/** The words a new table is named with, by zone letter: «Пайка 1_3». */
export const LETTER_WORDS: Readonly<Record<string, string>> = {
    a: 'Збирання',
    w: 'Зварка',
    s: 'Пайка',
    t: 'ВТК',
    p: 'Упаковка',
    b: 'Балансир',
    l: 'Стрічка',
    u: 'Тунель',
};

/** The rule the server checks a table code against, word for word. */
export const CODE_RULE = 'Код столу — латиниця, цифри й підкреслення, до 16 символів';
const CODE_RE = /^[0-9a-z_]{1,16}$/;
export const codeIsValid = (code: string): boolean => CODE_RE.test(code);

/**
 * The next free code in a zone: the letter, the highest row already used, and
 * the place after the last one in that row — `s4_8` is followed by `s4_9`. A
 * zone with no table yet starts at `{letter}1_1`. The person can type another
 * code; this is only where the field starts.
 */
export function suggestCode(letter: string, taken: Iterable<string>): string {
    const pattern = new RegExp(`^${letter}(\\d+)_(\\d+)$`);
    const places = new Map<number, number>();
    const used = new Set<string>();
    for (const code of taken) {
        used.add(code);
        const match = pattern.exec(code);
        if (!match) continue;
        const row = Number(match[1]);
        const place = Number(match[2]);
        places.set(row, Math.max(places.get(row) ?? 0, place));
    }
    if (places.size === 0) return `${letter}1_1`;
    const row = Math.max(...places.keys());
    let place = (places.get(row) ?? 0) + 1;
    while (used.has(`${letter}${row}_${place}`)) place += 1;
    return `${letter}${row}_${place}`;
}

/** The topmost zone under a point, or null when the point is in no zone. */
export function zoneAt(items: readonly HallItem[], x: number, y: number): HallItem | null {
    const zones = drawingOrder(items).filter((item) => item.kind === 'zone');
    for (let i = zones.length - 1; i >= 0; i -= 1) {
        const zone = zones[i];
        if (!zone) continue;
        if (x >= zone.x && x <= zone.x + zone.w && y >= zone.y && y <= zone.y + zone.h) {
            return zone;
        }
    }
    return null;
}

/**
 * The kinds drawn under everything else whatever their `z`: the personnel
 * board's frame («И-6»). A frame brought to the front would lay its grab
 * area over every card inside it, and nothing in it could be picked up again.
 * The hall's zone is not here: the hall keeps the order it always had.
 */
const BACKGROUND_KINDS: ReadonlySet<string> = new Set(['frame']);

const layerOf = (item: CanvasItem) => (BACKGROUND_KINDS.has(item.kind) ? 0 : 1);

/** Items bottom to top: frames first, then by `z`, and by list order within one `z`. */
export function drawingOrder<T extends CanvasItem>(items: readonly T[]): T[] {
    return items
        .map((item, index) => ({ item, index }))
        .sort(
            (a, b) => layerOf(a.item) - layerOf(b.item) || a.item.z - b.item.z || a.index - b.index,
        )
        .map(({ item }) => item);
}

/** A fresh id for a new item: `{kind}-{n}`, the smallest n no item uses. */
export function newItemId(kind: string, items: readonly CanvasItem[]): string {
    const ids = new Set(items.map((item) => item.id));
    let n = 1;
    while (ids.has(`${kind}-${n}`)) n += 1;
    return `${kind}-${n}`;
}

/** A drag of the whole item, landing on the snap grid. */
export function moveItem<T extends CanvasItem>(item: T, dx: number, dy: number): T {
    return { ...item, x: snap(item.x + dx), y: snap(item.y + dy) };
}

/**
 * A drag of the corner handle. A box keeps at least one snap step each way; a
 * line moves its end point and may point anywhere except back onto its start.
 */
export function resizeItem<T extends CanvasItem>(item: T, dx: number, dy: number): T {
    if (isLine(item)) {
        const w = snap(item.w + dx);
        const h = snap(item.h + dy);
        if (w === 0 && h === 0) return item;
        return { ...item, w, h };
    }
    return {
        ...item,
        w: Math.max(SNAP, snap(item.w + dx)),
        h: Math.max(SNAP, snap(item.h + dy)),
    };
}

/** Bring to the front or send to the back of everything else. */
export function restack<T extends CanvasItem>(
    items: readonly T[],
    id: string,
    where: 'front' | 'back',
): T[] {
    const others = items.filter((item) => item.id !== id).map((item) => item.z);
    const z = where === 'front' ? Math.max(0, ...others) + 1 : Math.min(0, ...others) - 1;
    return items.map((item) => (item.id === id ? { ...item, z } : item));
}

export interface Box {
    x: number;
    y: number;
    w: number;
    h: number;
}

/** The smallest box holding every item, or null for an empty plan. */
export function bounds(items: readonly CanvasItem[]): Box | null {
    if (items.length === 0) return null;
    let left = Infinity;
    let top = Infinity;
    let right = -Infinity;
    let bottom = -Infinity;
    for (const item of items) {
        left = Math.min(left, item.x, item.x + item.w);
        top = Math.min(top, item.y, item.y + item.h);
        right = Math.max(right, item.x, item.x + item.w);
        bottom = Math.max(bottom, item.y, item.y + item.h);
    }
    return { x: left, y: top, w: right - left, h: bottom - top };
}

/** The tables in the database that stand nowhere on the plan. */
export function tablesOffPlan(
    items: readonly HallItem[],
    tables: readonly WorkplaceWithBinding[],
): WorkplaceWithBinding[] {
    const placed = new Set(
        items
            .map((item) => item.payload.workplace_id)
            .filter((id): id is number => typeof id === 'number'),
    );
    return tables.filter((table) => !placed.has(table.id));
}

/** Every code a new table may not take: the rows' and the ones still on paper. */
export function takenCodes(
    items: readonly HallItem[],
    tables: readonly WorkplaceWithBinding[],
): Set<string> {
    const codes = new Set(tables.map((table) => table.code));
    for (const item of items) {
        if (item.payload.planned_code) codes.add(item.payload.planned_code);
    }
    return codes;
}

/**
 * The surname a table shows for the person at it: the plan's cell is 40 px,
 * so the whole name lives in the tooltip and the inspector, not on the table.
 */
export function surnameOf(fullName: string): string {
    return fullName.trim().split(/\s+/)[0] ?? fullName;
}

/** Where the camera is: the plan point at the canvas' top-left corner, and the zoom. */
export interface HallView {
    x: number;
    y: number;
    scale: number;
}

export const MIN_SCALE = 0.2;
export const MAX_SCALE = 4;

export const clampScale = (scale: number): number =>
    Math.min(MAX_SCALE, Math.max(MIN_SCALE, scale));

/** The camera that shows the whole box in a canvas of this size, with a margin. */
export function fitView(box: Box | null, width: number, height: number): HallView {
    if (!box || width <= 0 || height <= 0) return { x: -GRID, y: -GRID, scale: 1 };
    const margin = GRID;
    const scale = clampScale(Math.min(width / (box.w + 2 * margin), height / (box.h + 2 * margin)));
    // Centred: the spare room on the longer side is split both ways.
    const x = box.x - margin - (width / scale - box.w - 2 * margin) / 2;
    const y = box.y - margin - (height / scale - box.h - 2 * margin) / 2;
    return { x, y, scale };
}

/**
 * Two fingers on a phone («П-10»): the plan point that was under the fingers'
 * midpoint when they landed stays under the midpoint as they move, and the
 * zoom follows the distance between them.
 *
 * `anchor` is that plan point; `mid` is the midpoint now, in canvas pixels.
 */
export function pinchView(
    origin: HallView,
    anchor: { x: number; y: number },
    startDistance: number,
    distance: number,
    mid: { x: number; y: number },
): HallView {
    const ratio = startDistance > 0 ? distance / startDistance : 1;
    const scale = clampScale(origin.scale * ratio);
    return { scale, x: anchor.x - mid.x / scale, y: anchor.y - mid.y / scale };
}

/** Zoom by a factor about the canvas centre, the way the «+» and «−» buttons do. */
export function zoomAbout(view: HallView, factor: number, width: number, height: number): HallView {
    const scale = clampScale(view.scale * factor);
    const cx = view.x + width / 2 / view.scale;
    const cy = view.y + height / 2 / view.scale;
    return { scale, x: cx - width / 2 / scale, y: cy - height / 2 / scale };
}

/** The kinds «Додати» offers, in the order the toolbar shows them. */
export const ADDABLE: readonly { kind: HallItemKind; label: string }[] = [
    { kind: 'workplace', label: 'Стіл' },
    { kind: 'zone', label: 'Ділянка' },
    { kind: 'feeder', label: 'Фідер' },
    { kind: 'rack', label: 'Стелаж' },
    { kind: 'wall', label: 'Стіна' },
    { kind: 'door', label: 'Двері' },
    { kind: 'text', label: 'Напис' },
];

/** Said when «Стіл» is pressed with the last click outside every zone. */
export const TABLE_NEEDS_A_ZONE =
    'Клацніть на схемі всередині ділянки, куди ставите стіл: код стола підказує літера ділянки.';

/**
 * A new item where the person last clicked. A table is a table on paper: its
 * code is the next free one in the zone under the point, its name and stage
 * follow the zone's letter, and it gets a row only when somebody presses
 * «Створити стіл». A table outside every zone is refused with the sentence
 * above rather than given a code nobody chose.
 */
export function makeItem(
    kind: HallItemKind,
    x: number,
    y: number,
    items: readonly HallItem[],
    taken: ReadonlySet<string>,
): HallItem | string {
    const z =
        kind === 'zone'
            ? Math.min(0, ...items.map((item) => item.z))
            : Math.max(0, ...items.map((item) => item.z)) + 1;
    const base = { id: newItemId(kind, items), kind, x: snap(x), y: snap(y), z };
    switch (kind) {
        case 'workplace': {
            const zone = zoneAt(items, x, y);
            const letter = zone?.payload.letter;
            if (!letter) return TABLE_NEEDS_A_ZONE;
            const code = suggestCode(letter, taken);
            const place = code.slice(letter.length);
            const words = LETTER_WORDS[letter];
            return {
                ...base,
                w: GRID,
                h: GRID,
                payload: {
                    planned_code: code,
                    label_uk: words ? `${words} ${place}` : code,
                    station_kind: LETTER_KINDS[letter] ?? null,
                },
            };
        }
        case 'zone':
            return {
                ...base,
                w: 8 * GRID,
                h: 4 * GRID,
                payload: { label: 'Нова ділянка', letter: null },
            };
        case 'feeder':
            return { ...base, w: 2 * GRID, h: GRID, payload: { label: 'Фідер' } };
        case 'rack':
            return { ...base, w: 3 * GRID, h: 2 * GRID, payload: { label: 'Стелаж' } };
        case 'wall':
            return { ...base, w: 8 * GRID, h: 0, payload: { label: null } };
        case 'door':
            return { ...base, w: 2 * GRID, h: 0, payload: { label: null } };
        case 'text':
            return { ...base, w: 4 * GRID, h: GRID, payload: { text: 'Напис' } };
    }
}

/** A table already in the database, put on the plan at a point. */
export function placeTable(
    table: WorkplaceWithBinding,
    x: number,
    y: number,
    items: readonly HallItem[],
): HallItem {
    return {
        id: newItemId('workplace', items),
        kind: 'workplace',
        x: snap(x),
        y: snap(y),
        w: GRID,
        h: GRID,
        z: Math.max(0, ...items.map((item) => item.z)) + 1,
        payload: { workplace_id: table.id },
    };
}
