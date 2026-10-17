import {
    useRef,
    useState,
    type KeyboardEvent,
    type PointerEvent,
    type ReactNode,
    type WheelEvent,
} from 'react';

import type { HallItem, HallPayload } from '@/api/production.api';
import { stationKindLabel } from '@/features/production/stageLabels';
import {
    clampScale,
    drawingOrder,
    GRID,
    isLine,
    moveItem,
    pinchView,
    resizeItem,
    snap,
    SNAP,
    surnameOf,
    type CanvasItem,
    type HallView,
} from './hallCodes';

/**
 * What a hall table shape reads about its row: the code, the name, whether it
 * is on, and who sits there. `WorkplaceWithBinding` (the phone) and the
 * board's tables with today's seats («Я-1») both fit it.
 */
export interface HallTable {
    code: string;
    label_uk: string;
    station_kind: string | null;
    is_active: boolean;
    binding?: { full_name: string } | null;
}

/**
 * A layer drawn on the same camera and never touched («Я-1»): the hall's
 * scheme under the personnel board, or the board's cards over the scheme
 * while it is being drawn. It takes no pointer, so the items of the active
 * layer stay the only thing a click or a drag reaches.
 */
export interface PassiveLayer {
    /** Hall items drawn as the hall draws them. */
    hall?: readonly HallItem[];
    tables?: ReadonlyMap<number, HallTable>;
    /** Items drawn as HTML, each by `render`. */
    html?: readonly CanvasItem[];
    render?: (item: CanvasItem) => ReactNode;
    opacity?: number;
}

interface HallCanvasProps<T extends CanvasItem> {
    items: T[];
    /** The hall's tables by id, for who sits at each. The personnel board has none. */
    tables?: ReadonlyMap<number, HallTable>;
    /** Drawn under the items, untouchable («Я-1»). */
    under?: PassiveLayer;
    /** Drawn over the items, untouchable («Я-2»: the board's cards over the scheme). */
    over?: PassiveLayer;
    /**
     * An item that may be picked but never moved or resized («Я-1»: a table
     * card stands where the scheme puts it).
     */
    locked?: (item: T) => boolean;
    selectedId: string | null;
    editable: boolean;
    view: HallView;
    onView: (view: HallView) => void;
    onSelect: (id: string | null) => void;
    /** A drag ended: the item where it now stands. */
    onChange: (item: T) => void;
    /** A click on empty floor, in plan coordinates — where «Додати» puts the next thing. */
    onPoint?: (x: number, y: number) => void;
    /**
     * Delete or Backspace on the selected item («И-6»). The hall leaves it out
     * and removes through its inspector, so the keys do nothing there.
     */
    onRemove?: (id: string) => void;
    /**
     * Draws an item as HTML inside the plan («И-6»): a person card with a
     * photo, a note that wraps, a grid of cells — none of which one SVG
     * `<text>` line can hold. When given, it draws every item.
     */
    renderItem?: (item: T, selected: boolean) => ReactNode;
    /** What a screen reader hears for the plan. */
    label?: string;
    /** Prefix of the SVG pattern ids, so two canvases on one page never share one. */
    idPrefix?: string;
}

/** Screen pixels the background grid covers: wider than any monitor on the plant. */
const GRID_REACH = 4000;

const NO_TABLES: ReadonlyMap<number, HallTable> = new Map();

const HALL_LABEL = 'Схема залу. Стрілки пересувають вибране, Escape знімає вибір.';

type Drag<T> =
    | { mode: 'pan'; startX: number; startY: number; origin: HallView }
    | { mode: 'move' | 'resize'; startX: number; startY: number; item: T; moved: boolean }
    | { mode: 'pinch'; startDistance: number; origin: HallView; anchor: { x: number; y: number } };

interface Point {
    x: number;
    y: number;
}

const distanceOf = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);

/**
 * The hall drawn in plan pixels (40 to a workbook cell), panned and zoomed.
 *
 * SVG and pointer events rather than a drag-and-drop kit: the plan is a camera
 * over coordinates, and a kit that moves DOM boxes has to be told the zoom at
 * every step. Here a drag is the pointer's travel divided by the scale, landing
 * on the 20 px snap — nothing more.
 *
 * The item being dragged is drawn from local state and reported once, on
 * release, so a drag across the hall is one change to the draft, not sixty.
 *
 * The personnel board («И-6») is a second document on the same camera: its
 * items share the geometry (`CanvasItem`) and bring their own drawing
 * through `renderItem`, so pan, pinch, drag and resize stay one piece of code.
 */
export default function HallCanvas<T extends CanvasItem = HallItem>({
    items,
    tables = NO_TABLES,
    under,
    over,
    locked,
    selectedId,
    editable,
    view,
    onView,
    onSelect,
    onChange,
    onPoint,
    onRemove,
    renderItem,
    label = HALL_LABEL,
    idPrefix = 'hall',
}: HallCanvasProps<T>) {
    const svgRef = useRef<SVGSVGElement>(null);
    /** Every finger or pen on the plan now, by pointer id: two of them are a pinch. */
    const pointers = useRef(new Map<number, Point>());
    const [drag, setDrag] = useState<Drag<T> | null>(null);
    const [ghost, setGhost] = useState<T | null>(null);

    const toPlan = (clientX: number, clientY: number) => {
        const rect = svgRef.current?.getBoundingClientRect();
        const left = rect?.left ?? 0;
        const top = rect?.top ?? 0;
        return {
            x: view.x + (clientX - left) / view.scale,
            y: view.y + (clientY - top) / view.scale,
        };
    };

    /** Where two fingers are, as the midpoint in canvas pixels and the gap between them. */
    const fingers = (): { mid: Point; distance: number } | null => {
        const [a, b] = [...pointers.current.values()];
        if (!a || !b) return null;
        const rect = svgRef.current?.getBoundingClientRect();
        return {
            mid: {
                x: (a.x + b.x) / 2 - (rect?.left ?? 0),
                y: (a.y + b.y) / 2 - (rect?.top ?? 0),
            },
            distance: distanceOf(a, b),
        };
    };

    // In the capture phase, before any item sees it: a second finger landing
    // on a table must zoom the plan, never grab the table.
    const onPointerDownCapture = (event: PointerEvent<SVGSVGElement>) => {
        // A mouse has one pointer and the wheel; tracking it would leave a
        // stale entry whenever the button is let go outside the plan.
        if (event.pointerType === 'mouse') return;
        pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
        if (pointers.current.size !== 2) return;
        const pair = fingers();
        if (!pair) return;
        event.stopPropagation();
        event.currentTarget.setPointerCapture?.(event.pointerId);
        setGhost(null);
        setDrag({
            mode: 'pinch',
            startDistance: pair.distance,
            origin: view,
            anchor: { x: view.x + pair.mid.x / view.scale, y: view.y + pair.mid.y / view.scale },
        });
    };

    const forget = (pointerId: number) => {
        pointers.current.delete(pointerId);
    };

    const startPan = (event: PointerEvent<SVGSVGElement>) => {
        if (event.button !== 0) return;
        // Optional-called: a test DOM has no pointer capture, every browser does.
        event.currentTarget.setPointerCapture?.(event.pointerId);
        setDrag({ mode: 'pan', startX: event.clientX, startY: event.clientY, origin: view });
    };

    const startItem = (event: PointerEvent, item: T, mode: 'move' | 'resize') => {
        if (event.button !== 0) return;
        event.stopPropagation();
        onSelect(item.id);
        if (!editable || locked?.(item)) return;
        svgRef.current?.setPointerCapture?.(event.pointerId);
        setDrag({ mode, startX: event.clientX, startY: event.clientY, item, moved: false });
    };

    const onPointerMove = (event: PointerEvent<SVGSVGElement>) => {
        if (pointers.current.has(event.pointerId)) {
            pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
        }
        if (!drag) return;
        if (drag.mode === 'pinch') {
            const pair = fingers();
            if (pair) {
                onView(
                    pinchView(
                        drag.origin,
                        drag.anchor,
                        drag.startDistance,
                        pair.distance,
                        pair.mid,
                    ),
                );
            }
            return;
        }
        const dx = (event.clientX - drag.startX) / view.scale;
        const dy = (event.clientY - drag.startY) / view.scale;
        if (drag.mode === 'pan') {
            onView({ ...drag.origin, x: drag.origin.x - dx, y: drag.origin.y - dy });
            return;
        }
        // A tremor under half a snap step is a click, not a drag.
        if (!drag.moved && Math.abs(dx) < SNAP / 2 && Math.abs(dy) < SNAP / 2) return;
        if (!drag.moved) setDrag({ ...drag, moved: true });
        setGhost(
            drag.mode === 'move' ? moveItem(drag.item, dx, dy) : resizeItem(drag.item, dx, dy),
        );
    };

    const onPointerUp = (event: PointerEvent<SVGSVGElement>) => {
        forget(event.pointerId);
        if (drag?.mode === 'pinch') {
            // One finger lifted ends the pinch; nothing of it is a click.
            setDrag(null);
            return;
        }
        if (drag?.mode === 'pan') {
            const travelled =
                Math.abs(event.clientX - drag.startX) + Math.abs(event.clientY - drag.startY);
            // A click on empty floor, not a pan: it clears the selection and
            // tells the page where the next added thing should go.
            if (travelled < 4) {
                onSelect(null);
                const point = toPlan(event.clientX, event.clientY);
                onPoint?.(snap(point.x), snap(point.y));
            }
        } else if (drag && ghost && drag.moved) {
            onChange(ghost);
        }
        setDrag(null);
        setGhost(null);
    };

    const onWheel = (event: WheelEvent<SVGSVGElement>) => {
        const scale = clampScale(view.scale * (event.deltaY < 0 ? 1.15 : 1 / 1.15));
        const anchor = toPlan(event.clientX, event.clientY);
        const rect = svgRef.current?.getBoundingClientRect();
        const offsetX = event.clientX - (rect?.left ?? 0);
        const offsetY = event.clientY - (rect?.top ?? 0);
        // The point under the cursor stays under the cursor.
        onView({ scale, x: anchor.x - offsetX / scale, y: anchor.y - offsetY / scale });
    };

    const onKeyDown = (event: KeyboardEvent<SVGSVGElement>) => {
        const selected = items.find((item) => item.id === selectedId);
        if (event.key === 'Escape') {
            onSelect(null);
            return;
        }
        if (!selected || !editable) return;
        // Only while the plan has the focus, so a Backspace typed into the
        // inspector's field never reaches here.
        if ((event.key === 'Delete' || event.key === 'Backspace') && onRemove) {
            event.preventDefault();
            onRemove(selected.id);
            return;
        }
        if (locked?.(selected)) return;
        const step = event.shiftKey ? GRID : SNAP;
        const arrows: Record<string, [number, number]> = {
            ArrowLeft: [-step, 0],
            ArrowRight: [step, 0],
            ArrowUp: [0, -step],
            ArrowDown: [0, step],
        };
        const delta = arrows[event.key];
        if (!delta) return;
        event.preventDefault();
        onChange(moveItem(selected, delta[0], delta[1]));
    };

    const drawn = drawingOrder(items).map((item) => (ghost?.id === item.id ? ghost : item));

    return (
        <svg
            ref={svgRef}
            role="application"
            aria-label={label}
            tabIndex={0}
            className="h-full w-full touch-none select-none bg-canvas focus-visible:outline-2 focus-visible:outline-accent"
            onPointerDownCapture={onPointerDownCapture}
            onPointerDown={startPan}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={(event) => {
                forget(event.pointerId);
                setDrag(null);
                setGhost(null);
            }}
            onWheel={onWheel}
            onKeyDown={onKeyDown}
        >
            <defs>
                {/* Racks are storage, not benches: a hatch tells them apart from a table at a glance. */}
                <pattern
                    id={`${idPrefix}-rack`}
                    width="8"
                    height="8"
                    patternUnits="userSpaceOnUse"
                    patternTransform="rotate(45)"
                >
                    <line
                        x1="0"
                        y1="0"
                        x2="0"
                        y2="8"
                        className="stroke-line-strong"
                        strokeWidth="2"
                    />
                </pattern>
                <pattern
                    id={`${idPrefix}-grid`}
                    width={GRID}
                    height={GRID}
                    patternUnits="userSpaceOnUse"
                >
                    <path
                        d={`M ${GRID} 0 L 0 0 0 ${GRID}`}
                        fill="none"
                        className="stroke-line"
                        strokeWidth="0.5"
                    />
                </pattern>
            </defs>
            <g transform={`scale(${view.scale}) translate(${-view.x} ${-view.y})`}>
                {/* The workbook's cells under everything, wide enough for any screen at this zoom. */}
                <rect
                    x={Math.floor(view.x / GRID) * GRID - GRID}
                    y={Math.floor(view.y / GRID) * GRID - GRID}
                    width={GRID_REACH / view.scale + 2 * GRID}
                    height={GRID_REACH / view.scale + 2 * GRID}
                    fill={`url(#${idPrefix}-grid)`}
                    pointerEvents="none"
                />
                {under && <Passive layer={under} rackFill={`url(#${idPrefix}-rack)`} />}
                {drawn.map((item) => {
                    const selected = item.id === selectedId;
                    const movable = editable && !locked?.(item);
                    const onGrab = (event: PointerEvent, mode: 'move' | 'resize') =>
                        startItem(event, item, mode);
                    if (renderItem) {
                        return (
                            <HtmlShape
                                key={item.id}
                                item={item}
                                selected={selected}
                                editable={movable}
                                onGrab={onGrab}
                            >
                                {renderItem(item, selected)}
                            </HtmlShape>
                        );
                    }
                    // Without `renderItem` the items are the hall's: its page
                    // is the one caller that leaves it out.
                    const hallItem = item as unknown as HallItem;
                    const payload: HallPayload = hallItem.payload;
                    return (
                        <HallShape
                            key={item.id}
                            item={hallItem}
                            table={
                                typeof payload.workplace_id === 'number'
                                    ? tables.get(payload.workplace_id)
                                    : undefined
                            }
                            rackFill={`url(#${idPrefix}-rack)`}
                            selected={selected}
                            editable={movable}
                            onGrab={onGrab}
                        />
                    );
                })}
                {over && <Passive layer={over} rackFill={`url(#${idPrefix}-rack)`} />}
            </g>
        </svg>
    );
}

const noGrab = () => undefined;

/** A passive layer: drawn in the camera, untouchable, at its own opacity. */
function Passive({ layer, rackFill }: { layer: PassiveLayer; rackFill: string }) {
    const tables = layer.tables ?? NO_TABLES;
    return (
        <g pointerEvents="none" opacity={layer.opacity ?? 1} data-testid="passive-layer">
            {drawingOrder(layer.hall ?? []).map((item) => (
                <HallShape
                    key={`h-${item.id}`}
                    item={item}
                    table={
                        typeof item.payload.workplace_id === 'number'
                            ? tables.get(item.payload.workplace_id)
                            : undefined
                    }
                    rackFill={rackFill}
                    selected={false}
                    editable={false}
                    onGrab={noGrab}
                />
            ))}
            {layer.render &&
                drawingOrder(layer.html ?? []).map((item) => (
                    <foreignObject
                        key={`c-${item.id}`}
                        x={item.x}
                        y={item.y}
                        width={item.w}
                        height={item.h}
                    >
                        {layer.render?.(item)}
                    </foreignObject>
                ))}
        </g>
    );
}

interface HtmlShapeProps {
    item: CanvasItem;
    selected: boolean;
    editable: boolean;
    onGrab: (event: PointerEvent, mode: 'move' | 'resize') => void;
    children: ReactNode;
}

/**
 * One item drawn as HTML («И-6»). The drawing sits in a `<foreignObject>`
 * inside the camera's group, so it pans and zooms with the plan, and takes no
 * pointer events; a transparent rectangle over it is what the drag, the
 * selection and the resize handle see — the same single SVG shape every hall
 * item gives them.
 */
function HtmlShape({ item, selected, editable, onGrab, children }: HtmlShapeProps) {
    return (
        <g>
            <foreignObject
                x={item.x}
                y={item.y}
                width={item.w}
                height={item.h}
                pointerEvents="none"
            >
                {children}
            </foreignObject>
            <rect
                x={item.x}
                y={item.y}
                width={item.w}
                height={item.h}
                fill="transparent"
                className={`${editable ? 'cursor-move' : 'cursor-pointer'} ${selected ? 'stroke-accent' : ''}`}
                strokeWidth={selected ? 3 : 0}
                data-hall-item={item.id}
                onPointerDown={(event) => onGrab(event, 'move')}
            />
            {selected && editable && (
                <Handle
                    x={item.x + item.w}
                    y={item.y + item.h}
                    onGrab={(event) => onGrab(event, 'resize')}
                />
            )}
        </g>
    );
}

interface HallShapeProps {
    item: HallItem;
    table: HallTable | undefined;
    rackFill: string;
    selected: boolean;
    editable: boolean;
    onGrab: (event: PointerEvent, mode: 'move' | 'resize') => void;
}

function HallShape({ item, table, rackFill, selected, editable, onGrab }: HallShapeProps) {
    const outline = selected ? 'stroke-accent' : '';
    const grab = (event: PointerEvent) => onGrab(event, 'move');
    const cursor = editable ? 'cursor-move' : 'cursor-pointer';

    if (isLine(item)) {
        const door = item.kind === 'door';
        return (
            <g>
                <title>{item.payload.label ?? (door ? 'Двері' : 'Стіна')}</title>
                {/* A wide transparent stroke under the line: a 6 px wall is too thin to grab. */}
                <line
                    x1={item.x}
                    y1={item.y}
                    x2={item.x + item.w}
                    y2={item.y + item.h}
                    stroke="transparent"
                    strokeWidth={20}
                    className={cursor}
                    data-hall-item={item.id}
                    onPointerDown={grab}
                />
                <line
                    x1={item.x}
                    y1={item.y}
                    x2={item.x + item.w}
                    y2={item.y + item.h}
                    className={selected ? 'stroke-accent' : door ? 'stroke-warning' : 'stroke-ink'}
                    strokeWidth={door ? 4 : 6}
                    strokeDasharray={door ? '10 6' : undefined}
                    pointerEvents="none"
                />
                {selected && editable && (
                    <Handle
                        x={item.x + item.w}
                        y={item.y + item.h}
                        onGrab={(e) => onGrab(e, 'resize')}
                    />
                )}
            </g>
        );
    }

    if (item.kind === 'text') {
        return (
            <g>
                <rect
                    x={item.x}
                    y={item.y}
                    width={item.w}
                    height={item.h}
                    fill="transparent"
                    className={`${cursor} ${outline}`}
                    strokeWidth={selected ? 2 : 0}
                    data-hall-item={item.id}
                    onPointerDown={grab}
                />
                <text
                    x={item.x + 4}
                    y={item.y + 16}
                    className="fill-ink"
                    fontSize={13}
                    pointerEvents="none"
                >
                    {item.payload.text}
                </text>
                {selected && editable && (
                    <Handle
                        x={item.x + item.w}
                        y={item.y + item.h}
                        onGrab={(e) => onGrab(e, 'resize')}
                    />
                )}
            </g>
        );
    }

    const look = shapeLook(item, table);
    return (
        <g>
            <title>{look.title}</title>
            <rect
                x={item.x}
                y={item.y}
                width={item.w}
                height={item.h}
                rx={item.kind === 'zone' ? 0 : 3}
                fill={item.kind === 'rack' ? rackFill : undefined}
                className={`${look.box} ${outline} ${cursor}`}
                strokeWidth={selected ? 3 : look.stroke}
                strokeDasharray={look.dashed ? '6 4' : undefined}
                data-hall-item={item.id}
                onPointerDown={grab}
            />
            {look.lines.map((line, index) => (
                <text
                    key={index}
                    x={item.kind === 'zone' ? item.x + 8 : item.x + item.w / 2}
                    y={
                        item.kind === 'zone'
                            ? item.y + 18 + index * 14
                            : item.y + item.h / 2 + 4 + (index - (look.lines.length - 1) / 2) * 11
                    }
                    textAnchor={item.kind === 'zone' ? 'start' : 'middle'}
                    fontSize={item.kind === 'zone' ? 14 : index === 0 ? 10 : 8}
                    fontWeight={index === 0 ? 600 : 400}
                    className={look.ink}
                    pointerEvents="none"
                >
                    {line}
                </text>
            ))}
            {selected && editable && (
                <Handle
                    x={item.x + item.w}
                    y={item.y + item.h}
                    onGrab={(e) => onGrab(e, 'resize')}
                />
            )}
        </g>
    );
}

interface Look {
    box: string;
    ink: string;
    stroke: number;
    dashed: boolean;
    lines: string[];
    title: string;
}

/**
 * How an item reads at arm's length: a zone is a dashed frame with its name; a
 * table standing in the hall is a solid box, filled with the accent while
 * somebody sits at it and greyed while it is switched off; a table still on
 * paper is dashed and muted; feeders are tinted, racks hatched.
 */
function shapeLook(item: HallItem, table: HallTable | undefined): Look {
    const p = item.payload;
    switch (item.kind) {
        case 'zone': {
            const label = p.label ?? 'Ділянка';
            return {
                box: 'fill-surface-raised/40 stroke-line-strong',
                ink: 'fill-ink-muted',
                stroke: 1.5,
                dashed: true,
                lines: [p.letter ? `${label} · ${p.letter}` : label],
                title: label,
            };
        }
        case 'feeder':
            return {
                box: 'fill-warning/15 stroke-warning',
                ink: 'fill-ink',
                stroke: 1,
                dashed: false,
                lines: [p.label ?? 'Фідер'],
                title: p.label ?? 'Фідер',
            };
        case 'rack':
            return {
                box: 'stroke-line-strong',
                ink: 'fill-ink',
                stroke: 1,
                dashed: false,
                lines: [p.label ?? 'Стелаж'],
                title: p.label ?? 'Стелаж',
            };
        default:
            break;
    }

    // A table.
    if (!table) {
        const code = p.planned_code ?? '?';
        const ghostRow = typeof p.workplace_id === 'number';
        return {
            box: 'fill-canvas stroke-ink-subtle',
            ink: 'fill-ink-subtle',
            stroke: 1,
            dashed: true,
            lines: [ghostRow ? `№${p.workplace_id}` : code],
            title: ghostRow
                ? `Стола №${p.workplace_id} немає в списку столів`
                : `${p.label_uk ?? code} — ще не створено`,
        };
    }
    const person = table.binding;
    const kind = table.station_kind ? stationKindLabel(table.station_kind) : 'без етапу';
    if (!table.is_active) {
        return {
            box: 'fill-surface-hover stroke-line-strong',
            ink: 'fill-ink-subtle',
            stroke: 1,
            dashed: false,
            lines: [table.code],
            title: `${table.label_uk} (${table.code}) — вимкнений`,
        };
    }
    if (person) {
        return {
            box: 'fill-accent stroke-accent',
            ink: 'fill-on-accent',
            stroke: 1,
            dashed: false,
            lines: [table.code, surnameOf(person.full_name)],
            title: `${table.label_uk} (${table.code}), ${kind} — ${person.full_name}`,
        };
    }
    return {
        box: 'fill-surface stroke-ink-muted',
        ink: 'fill-ink',
        stroke: 1.5,
        dashed: false,
        lines: [table.code],
        title: `${table.label_uk} (${table.code}), ${kind} — вільний`,
    };
}

function Handle({ x, y, onGrab }: { x: number; y: number; onGrab: (event: PointerEvent) => void }) {
    return (
        <rect
            x={x - 6}
            y={y - 6}
            width={12}
            height={12}
            className="cursor-nwse-resize fill-accent stroke-on-accent"
            strokeWidth={1}
            onPointerDown={onGrab}
        />
    );
}
