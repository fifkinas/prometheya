import type {
    LayoutDetail,
    LayoutItem,
    LayoutQrItem,
    LayoutTextItem,
} from '@/api/labelLayouts.api';

/**
 * The editor's arithmetic over a label template («П-9»), pure.
 *
 * Everything is in printer dots, 8 to the millimetre, from the label's
 * top-left corner — the unit the head takes and the server stores. The screen
 * multiplies by its own scale only when it draws.
 *
 * None of this decides whether a layout prints. The server measures every
 * field at its widest value and refuses in a sentence; these functions only
 * draw the boxes it measures and propose a free spot for a field switched on,
 * so the person drags from somewhere sensible rather than from the corner.
 */

/** Half-open, in dots: [x0, x1) × [y0, y1). */
export interface Box {
    x0: number;
    y0: number;
    x1: number;
    y1: number;
}

/** Characters a text element is measured at: the widest value, or a free line's own text. */
export function charsOf(item: LayoutTextItem, detail: LayoutDetail): number {
    if (item.field === 'free') return Math.max(1, (item.text ?? '').trim().length);
    return detail.fields.find((field) => field.name === item.field)?.widest ?? 1;
}

const cellOf = (font: string, detail: LayoutDetail): [number, number] =>
    detail.cells[font] ?? detail.cells.D ?? [16, 24];

/** The side of the symbol, in dots. */
export function qrSide(item: LayoutQrItem, detail: LayoutDetail): number {
    return (detail.qr_modules ?? 21) * item.mul;
}

/** The ink an element can cover: a text line at its widest, the QR's modules. */
export function itemBox(item: LayoutItem, detail: LayoutDetail): Box {
    if (item.kind === 'qr') {
        const side = qrSide(item, detail);
        return { x0: item.x, y0: item.y, x1: item.x + side, y1: item.y + side };
    }
    const [width, height] = cellOf(item.font, detail);
    return {
        x0: item.x,
        y0: item.y,
        x1: item.x + charsOf(item, detail) * width * item.mult,
        y1: item.y + height * item.mult,
    };
}

/** The symbol and the four clear modules a scanner is promised around it. */
export function quietBox(item: LayoutQrItem, detail: LayoutDetail): Box {
    const ink = itemBox(item, detail);
    const quiet = detail.qr_quiet_modules * item.mul;
    return { x0: ink.x0 - quiet, y0: ink.y0 - quiet, x1: ink.x1 + quiet, y1: ink.y1 + quiet };
}

export function overlaps(a: Box, b: Box): boolean {
    return a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
}

/** The roll's printable area: everything but the margin the head cannot burn. */
export function printableArea(detail: LayoutDetail): Box {
    const margin = detail.margin_dots;
    return {
        x0: margin,
        y0: margin,
        x1: detail.roll.w * detail.dots_per_mm - margin,
        y1: detail.roll.h * detail.dots_per_mm - margin,
    };
}

/** Dots as millimetres the way a person reads them: «4», «2,5». */
export function mm(dots: number, dotsPerMm: number): string {
    const value = Math.round((dots / dotsPerMm) * 10) / 10;
    return String(value).replace('.', ',');
}

export function sameItems(a: LayoutItem[], b: LayoutItem[]): boolean {
    return JSON.stringify(a) === JSON.stringify(b);
}

/** The element at a new place, never left of or above the label's corner. */
export function moveTo<T extends LayoutItem>(item: T, x: number, y: number): T {
    return { ...item, x: Math.max(0, Math.round(x)), y: Math.max(0, Math.round(y)) };
}

/** A grid step for proposing a spot: one millimetre. */
const PLACE_STEP = 8;

/**
 * Where a field just switched on should first appear.
 *
 * The first spot, top to bottom and left to right on a millimetre grid, where
 * its widest box lies inside the printable area, clear of the QR's quiet zone
 * and of every other line. None found is the corner of the printable area: the
 * server's sentence then says why, and the person moves or shrinks something.
 */
export function placeText(
    items: LayoutItem[],
    item: LayoutTextItem,
    detail: LayoutDetail,
): LayoutTextItem {
    const area = printableArea(detail);
    const blocked = items.map((other) =>
        other.kind === 'qr' ? quietBox(other, detail) : itemBox(other, detail),
    );
    const probe = itemBox({ ...item, x: 0, y: 0 }, detail);
    const width = probe.x1;
    const height = probe.y1;
    for (let y = area.y0; y + height <= area.y1; y += PLACE_STEP) {
        for (let x = area.x0; x + width <= area.x1; x += PLACE_STEP) {
            const box = { x0: x, y0: y, x1: x + width, y1: y + height };
            if (!blocked.some((other) => overlaps(box, other))) return { ...item, x, y };
        }
    }
    return { ...item, x: area.x0, y: area.y0 };
}

/** A new text element of a field, at the smallest size, before it is placed. */
export function newText(field: string): LayoutTextItem {
    return {
        kind: 'text',
        field,
        x: 0,
        y: 0,
        font: 'D',
        mult: 1,
        bold: false,
        ...(field === 'free' ? { text: '' } : {}),
    };
}

/**
 * The drafts the person has made, for «Повернути» and «Повторити».
 *
 * Every committed change — a drag released, a switch flipped, a size stepped —
 * pushes one draft; undoing and then changing something drops the redo tail,
 * as every editor does.
 */
export interface Drafts {
    stack: LayoutItem[][];
    index: number;
}

export const startDrafts = (items: LayoutItem[]): Drafts => ({ stack: [items], index: 0 });

export const currentDraft = (drafts: Drafts): LayoutItem[] => drafts.stack[drafts.index] ?? [];

export function pushDraft(drafts: Drafts, items: LayoutItem[]): Drafts {
    if (sameItems(items, currentDraft(drafts))) return drafts;
    const stack = [...drafts.stack.slice(0, drafts.index + 1), items];
    return { stack, index: stack.length - 1 };
}

export const undoDraft = (drafts: Drafts): Drafts =>
    drafts.index > 0 ? { ...drafts, index: drafts.index - 1 } : drafts;

export const redoDraft = (drafts: Drafts): Drafts =>
    drafts.index < drafts.stack.length - 1 ? { ...drafts, index: drafts.index + 1 } : drafts;
