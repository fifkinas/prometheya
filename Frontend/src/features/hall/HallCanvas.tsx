import {
    useEffect,
    useLayoutEffect,
    useRef,
    useState,
    type CSSProperties,
    type KeyboardEvent,
    type PointerEvent,
    type ReactNode,
} from 'react';

import type { HallItem, HallPayload, ZoneColor } from '@/api/production.api';
import { stationKindLabel } from '@/features/production/stageLabels';
import {
    clampScale,
    drawingOrder,
    FIXTURE_WORDS,
    GRID,
    isLine,
    moveItem,
    pinchView,
    resizeItem,
    snap,
    SNAP,
    surnameOf,
    tintVar,
    wallWidth,
    zoneColorAt,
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
    /** Today's count with its stage word, «спаяно 46» (the partner's plan, «ЗВ-4»). */
    made?: string | null;
    /**
     * Which of the two lines a zoomed-out plan keeps when both no longer fit
     * («Імена · Штуки», «ЗВ-4»); absent, both are drawn.
     */
    line?: 'names' | 'counts';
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
    /**
     * A click on empty floor, in plan coordinates — where «Додати» puts the
     * next thing. A press inside a zone or on a room's floor reports it too
     * («Я-3»): the hall is rooms and zones edge to edge, and a table is added
     * where the person last pointed inside one.
     */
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
    /** A post's words, for a zone's «лише: …» line («Я-3»). Without it the line is left out. */
    postLabel?: (code: string) => string;
    /** What a screen reader hears for the plan. */
    label?: string;
    /** Prefix of the SVG pattern ids, so two canvases on one page never share one. */
    idPrefix?: string;
    /**
     * «1 клітинка = 0,5 м» in the canvas' corner. The print leaves it out: the
     * sheet's header says it once.
     */
    scaleNote?: boolean;
}

/** Screen pixels the background grid covers: wider than any monitor on the plant. */
const GRID_REACH = 4000;
/** Every fifth line of the grid is darker: 200 px, 2,5 m on the floor. */
const MAJOR = 5 * GRID;

const NO_TABLES: ReadonlyMap<number, HallTable> = new Map();

const HALL_LABEL = 'Схема залу. Стрілки пересувають вибране, Escape знімає вибір.';

/** The scale the owner's workbook implies: one cell is half a metre on the floor. */
export const SCALE_NOTE = '1 клітинка = 0,5 м';

type Drag<T> =
    | { mode: 'pan'; startX: number; startY: number; origin: HallView }
    | { mode: 'move' | 'resize'; startX: number; startY: number; item: T; moved: boolean }
    | { mode: 'pinch'; startDistance: number; origin: HallView; anchor: { x: number; y: number } };

interface Point {
    x: number;
    y: number;
}

const distanceOf = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);

/** The kinds a press on reports where it landed, besides picking them. */
const FLOOR_KINDS: ReadonlySet<string> = new Set(['zone', 'room']);

/** The pattern ids one canvas defines, by what they hatch. */
interface Patterns {
    rack: string;
    brick: string;
}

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
 *
 * Since «Я-3» (17.10.2026) the hall is drawn as a floor plan, not a diagram:
 * rooms with a floor, walls as bands by material, doors with their leaf,
 * windows, zones in eight named tints, tables in real proportions with their
 * state, equipment. Every screen that shows the hall — «Люди» and «Схема» in
 * «Розподіл», the phone's «Стіл» tab, the print — draws it here.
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
    postLabel,
    label = HALL_LABEL,
    idPrefix = 'hall',
    scaleNote = true,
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
        if (mode === 'move' && FLOOR_KINDS.has(item.kind)) {
            const point = toPlan(event.clientX, event.clientY);
            onPoint?.(snap(point.x), snap(point.y));
        }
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

    // The wheel over the plan only zooms; the page under it never scrolls
    // («И-6i», the owner's words of 24.10.2026). React attaches its `onWheel`
    // as a PASSIVE listener, where `preventDefault()` is ignored, so every
    // turn zoomed the plan AND scrolled whatever held it. A native listener
    // with `passive: false` is the only way to keep the page still. It is
    // attached once and reads the current camera through refs, so it never
    // zooms from a stale view. A trackpad pinch arrives as `ctrlKey` + wheel
    // and a two-finger swipe as a plain wheel: both zoom by the same rule.
    // A finger on a touch screen is a pointer, not a wheel — panning and the
    // two-finger pinch above are untouched.
    const viewRef = useRef(view);
    const onViewRef = useRef(onView);
    useLayoutEffect(() => {
        viewRef.current = view;
        onViewRef.current = onView;
    });
    useEffect(() => {
        const svg = svgRef.current;
        if (!svg) return undefined;
        const zoom = (event: globalThis.WheelEvent) => {
            event.preventDefault();
            if (event.deltaY === 0) return;
            const current = viewRef.current;
            const rect = svg.getBoundingClientRect();
            const offsetX = event.clientX - rect.left;
            const offsetY = event.clientY - rect.top;
            const anchor = {
                x: current.x + offsetX / current.scale,
                y: current.y + offsetY / current.scale,
            };
            const scale = clampScale(
                current.scale * (event.deltaY < 0 ? 1.15 : 1 / 1.15),
                current.scale,
            );
            // The point under the cursor stays under the cursor.
            const next = { scale, x: anchor.x - offsetX / scale, y: anchor.y - offsetY / scale };
            // Several wheel events can land before the next render: each
            // steps from the last one, not from the view the page drew.
            viewRef.current = next;
            onViewRef.current(next);
        };
        svg.addEventListener('wheel', zoom, { passive: false });
        return () => svg.removeEventListener('wheel', zoom);
    }, []);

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
    const patterns: Patterns = { rack: `${idPrefix}-rack`, brick: `${idPrefix}-brick` };
    const ownHall = renderItem ? [] : (items as unknown as HallItem[]);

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
            onKeyDown={onKeyDown}
        >
            <defs>
                {/* Racks are storage, not benches: a hatch tells them apart from a table at a glance. */}
                <pattern
                    id={patterns.rack}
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
                {/* Brick walls: the architect's diagonal hatch, in the warm ink. */}
                <pattern
                    id={patterns.brick}
                    width="5"
                    height="5"
                    patternUnits="userSpaceOnUse"
                    patternTransform="rotate(45)"
                >
                    <line
                        x1="0"
                        y1="0"
                        x2="0"
                        y2="5"
                        className="stroke-hall-brick"
                        strokeWidth="1.5"
                    />
                </pattern>
                {/* The workbook's cells, and every fifth line darker: a ruler
                    to count metres by, 1 cell = 0,5 m. */}
                <pattern
                    id={`${idPrefix}-grid`}
                    width={MAJOR}
                    height={MAJOR}
                    patternUnits="userSpaceOnUse"
                >
                    {[GRID, 2 * GRID, 3 * GRID, 4 * GRID].map((at) => (
                        <path
                            key={at}
                            d={`M ${at} 0 L ${at} ${MAJOR} M 0 ${at} L ${MAJOR} ${at}`}
                            fill="none"
                            className="stroke-line"
                            strokeWidth="0.5"
                        />
                    ))}
                    <path
                        d={`M ${MAJOR} 0 L 0 0 0 ${MAJOR}`}
                        fill="none"
                        className="stroke-line-strong"
                        strokeWidth="1"
                    />
                </pattern>
            </defs>
            <g transform={`scale(${view.scale}) translate(${-view.x} ${-view.y})`}>
                {/* The grid under everything, wide enough for any screen at this zoom. */}
                <rect
                    x={Math.floor(view.x / MAJOR) * MAJOR - MAJOR}
                    y={Math.floor(view.y / MAJOR) * MAJOR - MAJOR}
                    width={GRID_REACH / view.scale + 2 * MAJOR}
                    height={GRID_REACH / view.scale + 2 * MAJOR}
                    fill={`url(#${idPrefix}-grid)`}
                    pointerEvents="none"
                />
                {under && <Passive layer={under} patterns={patterns} postLabel={postLabel} />}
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
                            tint={
                                hallItem.kind === 'workplace'
                                    ? zoneColorAt(ownHall, hallItem)
                                    : null
                            }
                            patterns={patterns}
                            selected={selected}
                            editable={movable}
                            onGrab={onGrab}
                        />
                    );
                })}
                {/* Zone names over the equipment: a fixture drawn across a
                    zone's corner used to cover its name. */}
                {!renderItem && (
                    <ZoneNames items={drawn as unknown as HallItem[]} postLabel={postLabel} />
                )}
                {over && <Passive layer={over} patterns={patterns} postLabel={postLabel} />}
            </g>
            {/* The scale, in the top corner of the screen rather than of the
                plan: it holds at every zoom, stays clear of the zoom buttons
                every screen puts at the bottom right, and sits on its own
                surface so nothing drawn under it runs through the words. */}
            {scaleNote && (
                <foreignObject x="8" y="8" width="160" height="24" pointerEvents="none">
                    <span
                        data-testid="scale-note"
                        className="inline-block whitespace-nowrap rounded-sm border border-line bg-surface px-1.5 py-0.5 text-[11px] leading-4 text-ink-muted"
                    >
                        {SCALE_NOTE}
                    </span>
                </foreignObject>
            )}
        </svg>
    );
}

const noGrab = () => undefined;

/** A passive layer: drawn in the camera, untouchable, at its own opacity. */
function Passive({
    layer,
    patterns,
    postLabel,
}: {
    layer: PassiveLayer;
    patterns: Patterns;
    postLabel: ((code: string) => string) | undefined;
}) {
    const tables = layer.tables ?? NO_TABLES;
    const hall = layer.hall ?? [];
    return (
        <g pointerEvents="none" opacity={layer.opacity ?? 1} data-testid="passive-layer">
            {drawingOrder(hall).map((item) => (
                <HallShape
                    key={`h-${item.id}`}
                    item={item}
                    table={
                        typeof item.payload.workplace_id === 'number'
                            ? tables.get(item.payload.workplace_id)
                            : undefined
                    }
                    tint={item.kind === 'workplace' ? zoneColorAt(hall, item) : null}
                    patterns={patterns}
                    selected={false}
                    editable={false}
                    onGrab={noGrab}
                />
            ))}
            <ZoneNames items={hall} postLabel={postLabel} />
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

// =============================================================================
// «Я-3»: the floor plan's shapes
// =============================================================================

/**
 * A label laid over a hatch or a band keeps a rim of the floor round its
 * letters: legible over anything without a box behind it.
 */
const HALO_FLOOR: CSSProperties = {
    paintOrder: 'stroke',
    stroke: 'var(--p-hall-floor)',
    strokeWidth: 3,
    strokeLinejoin: 'round',
};

interface Segment {
    x1: number;
    y1: number;
    x2: number;
    y2: number;
}

const segmentOf = (item: CanvasItem): Segment => ({
    x1: item.x,
    y1: item.y,
    x2: item.x + item.w,
    y2: item.y + item.h,
});

/** The unit normal on the segment's left (y down, as the screen), and its length. */
function leftNormal({ x1, y1, x2, y2 }: Segment): { nx: number; ny: number; length: number } {
    const length = Math.hypot(x2 - x1, y2 - y1) || 1;
    return { nx: (y2 - y1) / length, ny: -(x2 - x1) / length, length };
}

const offset = (s: Segment, by: number): Segment => {
    const { nx, ny } = leftNormal(s);
    return { x1: s.x1 + nx * by, y1: s.y1 + ny * by, x2: s.x2 + nx * by, y2: s.y2 + ny * by };
};

function Line({
    s,
    className,
    width,
    stroke,
    dash,
    cap = 'butt',
}: {
    s: Segment;
    className?: string;
    width: number;
    stroke?: string;
    dash?: string;
    cap?: 'butt' | 'square';
}) {
    return (
        <line
            x1={s.x1}
            y1={s.y1}
            x2={s.x2}
            y2={s.y2}
            className={className}
            stroke={stroke}
            strokeWidth={width}
            strokeDasharray={dash}
            strokeLinecap={cap}
            pointerEvents="none"
        />
    );
}

/**
 * A wall as it is drawn on a builder's plan: concrete solid, brick hatched in
 * the warm ink inside a thin outline, a partition two thin lines, glass a
 * blue band with one line in it. 12 px thick, 6 px thin.
 */
function WallBand({
    s,
    material,
    thickness,
    brick,
}: {
    s: Segment;
    material: HallPayload['material'];
    thickness: HallPayload['thickness'];
    brick: string;
}) {
    const width = wallWidth(thickness);
    switch (material) {
        case 'brick':
            return (
                <g data-wall="brick">
                    <Line s={s} className="stroke-hall-brick" width={width} cap="square" />
                    <Line s={s} className="stroke-hall-floor" width={width - 2} />
                    <Line s={s} stroke={`url(#${brick})`} width={width - 2} />
                </g>
            );
        case 'partition':
            return (
                <g data-wall="partition">
                    <Line
                        s={offset(s, width / 2 - 0.75)}
                        className="stroke-hall-wall"
                        width={1.5}
                    />
                    <Line
                        s={offset(s, -(width / 2 - 0.75))}
                        className="stroke-hall-wall"
                        width={1.5}
                    />
                </g>
            );
        case 'glass':
            return (
                <g data-wall="glass">
                    <Line s={s} className="stroke-hall-glass" width={width} />
                    <Line s={s} className="stroke-hall-wall" width={1} />
                </g>
            );
        default:
            return (
                <g data-wall="concrete">
                    <Line s={s} className="stroke-hall-wall" width={width} cap="square" />
                </g>
            );
    }
}

/** The opening in a wall and its leaf: the line's length is the door's width. */
function DoorMark({ s, swing }: { s: Segment; swing: HallPayload['swing'] }) {
    const { nx, ny, length } = leftNormal(s);
    const side = swing === 'right' ? -1 : 1;
    const tipX = s.x1 + nx * length * side;
    const tipY = s.y1 + ny * length * side;
    // Turning from the opening towards the left normal is anticlockwise on a
    // screen whose y runs down.
    const sweep = side === 1 ? 0 : 1;
    return (
        <g data-door={swing ?? 'left'}>
            {/* The gap: the floor laid over whatever wall runs under the door. */}
            <Line s={s} className="stroke-hall-floor" width={14} />
            <Line
                s={{ x1: s.x1, y1: s.y1, x2: tipX, y2: tipY }}
                className="stroke-hall-wall"
                width={2}
            />
            <path
                d={`M ${s.x2} ${s.y2} A ${length} ${length} 0 0 ${sweep} ${tipX} ${tipY}`}
                fill="none"
                className="stroke-hall-wall"
                strokeWidth={1}
                pointerEvents="none"
            />
        </g>
    );
}

/** A window: two thin lines with the glass between, over the wall it sits in. */
function WindowMark({ s }: { s: Segment }) {
    return (
        <g data-window="">
            <Line s={s} className="stroke-hall-floor" width={12} />
            <Line s={s} className="stroke-hall-glass" width={8} />
            <Line s={offset(s, 4)} className="stroke-hall-wall" width={1} />
            <Line s={offset(s, -4)} className="stroke-hall-wall" width={1} />
        </g>
    );
}

interface HallShapeProps {
    item: HallItem;
    table: HallTable | undefined;
    /** The tint of the zone a table stands in, for its reserved fill. */
    tint: ZoneColor | null;
    patterns: Patterns;
    selected: boolean;
    editable: boolean;
    onGrab: (event: PointerEvent, mode: 'move' | 'resize') => void;
}

const KIND_WORDS: Partial<Record<HallItem['kind'], string>> = {
    wall: 'Стіна',
    door: 'Двері',
    window: 'Вікно',
};

function HallShape({ item, table, tint, patterns, selected, editable, onGrab }: HallShapeProps) {
    const grab = (event: PointerEvent) => onGrab(event, 'move');
    const cursor = editable ? 'cursor-move' : 'cursor-pointer';
    const p = item.payload;
    const handle = selected && editable && (
        <Handle x={item.x + item.w} y={item.y + item.h} onGrab={(e) => onGrab(e, 'resize')} />
    );
    /** The whole box: what a click picks and a drag moves. */
    const grabBox = (
        <rect
            x={item.x}
            y={item.y}
            width={item.w}
            height={item.h}
            fill="transparent"
            className={cursor}
            data-hall-item={item.id}
            onPointerDown={grab}
        />
    );
    const outline = selected && (
        <rect
            x={item.x - 2}
            y={item.y - 2}
            width={item.w + 4}
            height={item.h + 4}
            fill="none"
            className="stroke-accent"
            strokeWidth={2}
            pointerEvents="none"
        />
    );

    if (isLine(item)) {
        const s = segmentOf(item);
        return (
            <g data-kind={item.kind}>
                <title>{p.label ?? KIND_WORDS[item.kind] ?? ''}</title>
                {item.kind === 'door' ? (
                    <DoorMark s={s} swing={p.swing} />
                ) : item.kind === 'window' ? (
                    <WindowMark s={s} />
                ) : (
                    <WallBand
                        s={s}
                        material={p.material}
                        thickness={p.thickness}
                        brick={patterns.brick}
                    />
                )}
                {selected && <Line s={s} className="stroke-accent" width={2} dash="6 4" />}
                {/* A wide transparent stroke over the line: a 6 px wall is too thin to grab. */}
                <line
                    x1={s.x1}
                    y1={s.y1}
                    x2={s.x2}
                    y2={s.y2}
                    stroke="transparent"
                    strokeWidth={20}
                    className={cursor}
                    data-hall-item={item.id}
                    onPointerDown={grab}
                />
                {handle}
            </g>
        );
    }

    switch (item.kind) {
        case 'room': {
            const { x, y, w, h } = item;
            const edges: Segment[] = [
                { x1: x, y1: y, x2: x + w, y2: y },
                { x1: x + w, y1: y, x2: x + w, y2: y + h },
                { x1: x + w, y1: y + h, x2: x, y2: y + h },
                { x1: x, y1: y + h, x2: x, y2: y },
            ];
            return (
                <g data-kind="room">
                    <title>{p.label ?? 'Приміщення'}</title>
                    <rect
                        x={x}
                        y={y}
                        width={w}
                        height={h}
                        className="fill-hall-floor"
                        pointerEvents="none"
                    />
                    {edges.map((edge, index) => (
                        <WallBand
                            key={index}
                            s={edge}
                            material={p.material}
                            thickness={p.thickness}
                            brick={patterns.brick}
                        />
                    ))}
                    {p.label && (
                        <text
                            x={x}
                            y={y - wallWidth(p.thickness) / 2 - 6}
                            fontSize={12}
                            fontWeight={600}
                            className="fill-ink-muted"
                            pointerEvents="none"
                        >
                            {p.label}
                        </text>
                    )}
                    {/* Only the walls pick the room: its floor is where people
                        pan, point and add, so the inside takes no pointer. */}
                    <rect
                        x={x}
                        y={y}
                        width={w}
                        height={h}
                        fill="none"
                        stroke="transparent"
                        strokeWidth={16}
                        pointerEvents="stroke"
                        className={cursor}
                        data-hall-item={item.id}
                        onPointerDown={grab}
                    />
                    {outline}
                    {handle}
                </g>
            );
        }
        case 'zone': {
            // The name is drawn by `ZoneNames`, over everything in the zone.
            const color = tintVar(p.color);
            return (
                <g data-kind="zone" data-tint={p.color ?? 'graphite'}>
                    <title>{p.label ?? 'Зона'}</title>
                    <rect
                        x={item.x}
                        y={item.y}
                        width={item.w}
                        height={item.h}
                        style={{ fill: color, fillOpacity: 0.18, stroke: color }}
                        strokeWidth={1}
                        className={cursor}
                        data-hall-item={item.id}
                        onPointerDown={grab}
                    />
                    {outline}
                    {handle}
                </g>
            );
        }
        case 'text':
            return (
                <g data-kind="text">
                    <rect
                        x={item.x}
                        y={item.y}
                        width={item.w}
                        height={item.h}
                        fill="transparent"
                        className={`${cursor} ${selected ? 'stroke-accent' : ''}`}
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
                        {p.text}
                    </text>
                    {handle}
                </g>
            );
        case 'feeder': {
            const side = Math.min(24, item.h - 8, item.w - 8);
            const top = item.y + (item.h - side) / 2;
            return (
                <g data-kind="feeder">
                    <title>{p.label ?? 'Фідер'}</title>
                    <rect
                        x={item.x + 4}
                        y={top}
                        width={side}
                        height={side}
                        rx={2}
                        className="fill-surface stroke-warning"
                        strokeWidth={1.5}
                        pointerEvents="none"
                    />
                    <text
                        x={item.x + 4 + side / 2}
                        y={top + side / 2 + 4}
                        textAnchor="middle"
                        fontSize={12}
                        fontWeight={700}
                        className="fill-ink"
                        pointerEvents="none"
                    >
                        Ф
                    </text>
                    <text
                        x={item.x + side + 10}
                        y={item.y + item.h / 2 + 4}
                        fontSize={10}
                        className="fill-ink"
                        style={HALO_FLOOR}
                        pointerEvents="none"
                    >
                        {p.label}
                    </text>
                    {grabBox}
                    {outline}
                    {handle}
                </g>
            );
        }
        case 'rack':
            return (
                <g data-kind="rack">
                    <title>{p.label ?? 'Стелаж'}</title>
                    <rect
                        x={item.x}
                        y={item.y}
                        width={item.w}
                        height={item.h}
                        rx={2}
                        fill={`url(#${patterns.rack})`}
                        className="stroke-line-strong"
                        strokeWidth={1}
                        pointerEvents="none"
                    />
                    <CentredLabel item={item} text={p.label ?? 'Стелаж'} className="fill-ink" />
                    {grabBox}
                    {outline}
                    {handle}
                </g>
            );
        case 'fixture': {
            // An unnamed fixture says what kind it is rather than nothing.
            const name = p.label?.trim() || FIXTURE_WORDS[p.kind ?? 'other'];
            return (
                <g data-kind="fixture" data-fixture={p.kind ?? 'other'}>
                    <title>{name}</title>
                    <FixtureDrawing item={item} />
                    {p.kind !== 'column' && (
                        <CentredLabel item={item} text={name} className="fill-ink-muted" />
                    )}
                    {grabBox}
                    {outline}
                    {handle}
                </g>
            );
        }
        default:
            break;
    }

    // A table.
    const face = hallTableFace(item, table, tint);
    return (
        <g data-kind="workplace">
            <title>{face.title}</title>
            <foreignObject
                x={item.x}
                y={item.y}
                width={item.w}
                height={item.h}
                pointerEvents="none"
            >
                <TableFace {...face} />
            </foreignObject>
            {grabBox}
            {outline}
            {handle}
        </g>
    );
}

/**
 * Every zone's name and letter, and its «лише: …» line, drawn after the items
 * of its layer: a fixture or a rack laid across a zone's corner no longer hides
 * which zone it is (the browser look, 17.10.2026 — «Тунель · u»). A rim of the
 * floor round the letters keeps them legible over whatever lies under them.
 */
function ZoneNames({
    items,
    postLabel,
}: {
    items: readonly HallItem[];
    postLabel: ((code: string) => string) | undefined;
}) {
    const zones = drawingOrder(items).filter((item) => item.kind === 'zone');
    if (zones.length === 0) return null;
    return (
        <g pointerEvents="none" data-testid="zone-names">
            {zones.map((zone) => {
                const p = zone.payload;
                const name = p.label ?? 'Зона';
                const posts = (p.posts ?? []).filter(Boolean);
                return (
                    <g key={zone.id} data-zone-name={zone.id}>
                        <text
                            x={zone.x + 8}
                            y={zone.y + 17}
                            fontSize={13}
                            fontWeight={600}
                            style={{
                                ...HALO_FLOOR,
                                fill: tintVar(p.color),
                                fontVariantCaps: 'all-small-caps',
                                letterSpacing: '0.04em',
                            }}
                        >
                            {p.letter ? `${name} · ${p.letter}` : name}
                        </text>
                        {postLabel && posts.length > 0 && (
                            <text
                                x={zone.x + 8}
                                y={zone.y + 31}
                                fontSize={10}
                                className="fill-ink-muted"
                                style={HALO_FLOOR}
                            >
                                {`лише: ${posts.map(postLabel).join(', ')}`}
                            </text>
                        )}
                    </g>
                );
            })}
        </g>
    );
}

/** A small label in the middle of a box, turned along a tall narrow one. */
function CentredLabel({
    item,
    text,
    className,
}: {
    item: CanvasItem;
    text: string;
    className: string;
}) {
    const cx = item.x + item.w / 2;
    const cy = item.y + item.h / 2;
    const upright = item.h > item.w * 1.5;
    return (
        <text
            x={cx}
            y={cy + 4}
            textAnchor="middle"
            fontSize={10}
            fontWeight={600}
            className={className}
            style={HALO_FLOOR}
            transform={upright ? `rotate(-90 ${cx} ${cy})` : undefined}
            pointerEvents="none"
        >
            {text}
        </text>
    );
}

/**
 * Equipment by its kind: a tunnel is a long box with chevrons along its run,
 * a belt a box with its dashed centre line, a machine a box with a corner
 * mark, a column a solid square, a cabinet a box split down the middle.
 */
function FixtureDrawing({ item }: { item: HallItem }) {
    const { x, y, w, h } = item;
    const kind = item.payload.kind ?? 'other';
    const tall = h >= w;
    const box = (
        <rect
            x={x}
            y={y}
            width={w}
            height={h}
            rx={2}
            className={
                kind === 'column' ? 'fill-hall-wall' : 'fill-surface-raised stroke-hall-wall'
            }
            strokeWidth={1.5}
            pointerEvents="none"
        />
    );
    if (kind === 'tunnel') {
        const run = tall ? h : w;
        const marks: string[] = [];
        for (let at = GRID / 2; at < run - 4; at += GRID) {
            marks.push(
                tall
                    ? `${x + w * 0.25},${y + at - 5} ${x + w / 2},${y + at + 3} ${x + w * 0.75},${y + at - 5}`
                    : `${x + at - 5},${y + h * 0.25} ${x + at + 3},${y + h / 2} ${x + at - 5},${y + h * 0.75}`,
            );
        }
        return (
            <g>
                {box}
                {marks.map((points) => (
                    <polyline
                        key={points}
                        points={points}
                        fill="none"
                        className="stroke-ink-subtle"
                        strokeWidth={1.5}
                        pointerEvents="none"
                    />
                ))}
            </g>
        );
    }
    if (kind === 'belt') {
        const centre: Segment = tall
            ? { x1: x + w / 2, y1: y + 4, x2: x + w / 2, y2: y + h - 4 }
            : { x1: x + 4, y1: y + h / 2, x2: x + w - 4, y2: y + h / 2 };
        return (
            <g>
                {box}
                <Line s={centre} className="stroke-ink-subtle" width={1.5} dash="6 4" />
            </g>
        );
    }
    if (kind === 'machine') {
        const mark = Math.min(12, w / 2, h / 2);
        return (
            <g>
                {box}
                <path
                    d={`M ${x} ${y} L ${x + mark} ${y} L ${x} ${y + mark} Z`}
                    className="fill-hall-wall"
                    pointerEvents="none"
                />
            </g>
        );
    }
    if (kind === 'cabinet') {
        return (
            <g>
                {box}
                <Line
                    s={{ x1: x + w / 2, y1: y, x2: x + w / 2, y2: y + h }}
                    className="stroke-hall-wall"
                    width={1}
                />
            </g>
        );
    }
    return box;
}

// =============================================================================
// «Я-3»: a table, drawn once for every screen
// =============================================================================

/** Where a table stands in its life: in the hall, off, still on paper, or lost. */
export type TableState = 'on' | 'off' | 'stub' | 'gone';

/** One person on a table: the photo dot and the surname. */
export interface TableChip {
    name: string;
    photo?: string | undefined;
}

export interface TableFaceProps {
    /** The code, large: what a manager reads the floor by. */
    code: string;
    /** The table's name, small, when nothing else claims the line. */
    label?: string | null | undefined;
    state: TableState;
    /** A scanning station stands on it: the monitor mark on the top edge. */
    monitor: boolean;
    /** The tint of the zone it stands in; graphite outside every zone. */
    tint?: ZoneColor | null | undefined;
    /** People or posts set for the day, or somebody sitting there: the zone's tint at full. */
    reserved?: boolean | undefined;
    /** Who the plan seats there («Люди»). */
    seated?: readonly TableChip[] | undefined;
    /** The rule in a word or two when it names posts: «лише: Паяльщик». */
    short?: string | undefined;
    /** The surname at the table now, from the open binding (today only). */
    live?: string | null | undefined;
    /** Today's count with its stage word, «спаяно 46» («ЗВ-4»). */
    made?: string | null | undefined;
    title?: string | undefined;
}

/** The state said as the card's caption, when nothing else claims the lines. */
const STATE_WORDS: Record<Exclude<TableState, 'on'>, string> = {
    off: 'вимкнено',
    stub: 'ще немає в книзі залу',
    gone: 'немає в списку столів',
};

/** The state said in one short line under somebody's name or a rule. */
const STATE_SHORT: Record<Exclude<TableState, 'on'>, string> = {
    off: 'вимкнено',
    stub: 'заготовка',
    gone: 'немає в списку',
};

/** The off state's grey hatch, in the line token. */
const OFF_HATCH =
    'repeating-linear-gradient(45deg, var(--p-line-strong) 0 1px, transparent 1px 6px), var(--p-surface)';

const sameName = (a: string, b: string) =>
    surnameOf(a).toLocaleLowerCase('uk') === surnameOf(b).toLocaleLowerCase('uk');

function PhotoDot({ chip }: { chip: TableChip }) {
    return chip.photo ? (
        <img
            src={chip.photo}
            alt=""
            width={10}
            height={10}
            className="h-2.5 w-2.5 shrink-0 rounded-full object-cover"
        />
    ) : (
        <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-full bg-current opacity-60" />
    );
}

/**
 * A table in real proportions («Я-3»): a rounded 4 px box with a hairline,
 * the code in tabular figures, then at most two small lines — who is planned
 * there, what the rule says, «зараз: …» when somebody sits there now, and the
 * state when the table is not simply on. Reserved for the day it takes its
 * zone's tint at full strength, with the ink chosen for that tint
 * (`on-zone`); still on paper it is dashed.
 *
 * Switched off it stays hatched grey and says «вимкнено» whatever the plan
 * puts on it: the 56 seeded benches start off, and a bench planned by posts
 * must not read as a working one («Я» review, 17.10.2026). Its zone's tint
 * goes to the border instead.
 *
 * The sizes are counted, not hoped for: the code 12 px and two 11 px lines
 * with a pixel between are 36 px, inside the 38 px a 40 px table leaves
 * within its border — the third line used to be clipped at 100 %.
 *
 * HTML inside the plan rather than SVG text: a surname must truncate inside
 * 80 px and a photo dot sit beside it, which one `<text>` line cannot do.
 */
export function TableFace({
    code,
    label,
    state,
    monitor,
    tint,
    reserved = false,
    seated = [],
    short,
    live,
    made,
    title,
}: TableFaceProps) {
    const off = state === 'off';
    const filled = reserved && state !== 'gone';
    const style: CSSProperties = off
        ? {
              background: OFF_HATCH,
              ...(filled && { borderColor: tintVar(tint), borderWidth: 2 }),
          }
        : filled
          ? {
                background: tintVar(tint),
                color: 'var(--p-on-zone)',
                borderColor: tintVar(tint),
            }
          : {};
    const tone = off
        ? filled
            ? 'text-ink'
            : 'text-ink-muted'
        : filled
          ? ''
          : state === 'on'
            ? 'bg-surface-raised text-ink'
            : 'bg-canvas text-ink-subtle';
    const border =
        state === 'stub' || state === 'gone'
            ? 'border-dashed border-line-strong'
            : filled
              ? ''
              : 'border-ink-subtle';

    const liveSeated = live ? seated.find((chip) => sameName(chip.name, live)) : undefined;
    const others = liveSeated ? seated.filter((chip) => chip !== liveSeated) : seated;
    const stateKey = state === 'on' ? null : state;
    const lines: ReactNode[] = [];
    const [first] = others;
    if (first) {
        lines.push(
            <span className="flex min-w-0 items-center gap-0.5" data-chip="">
                <PhotoDot chip={first} />
                <span className="truncate">
                    {surnameOf(first.name)}
                    {others.length > 1 ? ` +${others.length - 1}` : ''}
                </span>
            </span>,
        );
    } else if (!liveSeated && short) {
        lines.push(<span className="truncate">{short}</span>);
    }
    if (live) {
        lines.push(
            <span className="flex min-w-0 items-center gap-0.5 font-semibold" data-live="">
                {liveSeated && <PhotoDot chip={liveSeated} />}
                <span className="truncate">{`зараз: ${surnameOf(live)}`}</span>
            </span>,
        );
    }
    if (made) {
        lines.push(
            <span className="truncate font-semibold tabular-nums" data-made="">
                {made}
            </span>,
        );
    }
    // The state: the whole caption over two lines when it is all the card
    // says, a short word under the name or the rule otherwise.
    let caption: ReactNode = null;
    if (stateKey && lines.length === 0) {
        caption = (
            <span className="line-clamp-2 text-[10px] leading-[11px]" data-state-words="">
                {STATE_WORDS[stateKey]}
            </span>
        );
    } else if (stateKey && lines.length < 2) {
        lines.push(
            <span className="truncate" data-state-words="">
                {STATE_SHORT[stateKey]}
            </span>,
        );
    } else if (lines.length === 0 && label) {
        lines.push(<span className="truncate opacity-80">{label}</span>);
    }

    return (
        <div
            title={title}
            data-table-state={state}
            data-reserved={filled ? '' : undefined}
            style={style}
            className={`relative flex h-full w-full flex-col items-center justify-center overflow-hidden rounded-[4px] border px-1 text-center leading-none ${tone} ${border}`}
        >
            {monitor && (
                // A monitor on its stand, on the top edge: a scanning station.
                <span
                    aria-hidden="true"
                    className="absolute right-1 top-0.5 flex flex-col items-center"
                >
                    <span className="block h-1.5 w-2.5 rounded-[1px] border border-current opacity-70" />
                    <span className="block h-0.5 w-px bg-current opacity-70" />
                </span>
            )}
            <span className="max-w-full truncate text-[12px] font-semibold leading-[12px] tabular-nums">
                {code}
            </span>
            {caption && <span className="mt-px max-w-full">{caption}</span>}
            {lines.map((line, index) => (
                <span
                    key={index}
                    className="mt-px flex max-w-full justify-center text-[10px] leading-[11px]"
                >
                    {line}
                </span>
            ))}
        </div>
    );
}

/** A hall table's face from its row and who sits there now (the phone, «Схема»). */
function hallTableFace(
    item: HallItem,
    table: HallTable | undefined,
    tint: ZoneColor | null,
): TableFaceProps & { title: string } {
    const p = item.payload;
    if (!table) {
        const ghostRow = typeof p.workplace_id === 'number';
        const code = ghostRow ? `№${p.workplace_id}` : (p.planned_code ?? '?');
        return {
            code,
            label: p.label_uk,
            state: ghostRow ? 'gone' : 'stub',
            monitor: Boolean(p.station_kind),
            tint,
            title: ghostRow
                ? `Столу №${p.workplace_id} немає в списку столів`
                : `${p.label_uk ?? code} — ще немає в книзі залу`,
        };
    }
    const person = table.binding;
    const kind = table.station_kind ? stationKindLabel(table.station_kind) : 'без етапу';
    const made = table.made ?? null;
    const base = !table.is_active
        ? `${table.label_uk} (${table.code}) — вимкнений`
        : person
          ? `${table.label_uk} (${table.code}), ${kind} — ${person.full_name}`
          : `${table.label_uk} (${table.code}), ${kind} — вільний`;
    return {
        code: table.code,
        label: table.label_uk,
        state: table.is_active ? 'on' : 'off',
        monitor: Boolean(table.station_kind),
        tint,
        reserved: Boolean(person),
        live: table.line === 'counts' ? null : (person?.full_name ?? null),
        made: table.line === 'names' ? null : made,
        title: made ? `${base}, сьогодні ${made}` : base,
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
