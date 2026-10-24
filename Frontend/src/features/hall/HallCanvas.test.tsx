import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { HallItem } from '@/api/production.api';
import HallCanvas, { TableFace, type TableFaceProps } from './HallCanvas';
import type { CanvasItem, HallView } from './hallCodes';

/**
 * The canvas both documents stand on («О-5», «И-6»). The hall page's own
 * tests click through it; these pin what the personnel board added — an item
 * drawn as HTML, the optional tables, Delete — and the drag both rely on.
 */

interface Card extends CanvasItem {
    payload: { name: string };
}

const CARD: Card = {
    id: 'person-1',
    kind: 'person',
    x: 40,
    y: 40,
    w: 160,
    h: 80,
    z: 1,
    payload: { name: 'Бондар І.' },
};

const VIEW: HallView = { x: 0, y: 0, scale: 1 };

function renderBoard(overrides: Partial<Parameters<typeof HallCanvas<Card>>[0]> = {}) {
    const props = {
        items: [CARD],
        selectedId: null,
        editable: true,
        view: VIEW,
        onView: vi.fn(),
        onSelect: vi.fn(),
        onChange: vi.fn(),
        renderItem: (item: Card) => <span>{item.payload.name}</span>,
        label: 'Дошка',
        idPrefix: 'canvas-test',
        ...overrides,
    };
    const view = render(<HallCanvas<Card> {...props} />);
    return { ...view, props };
}

const grab = (container: HTMLElement, id: string) => {
    const target = container.querySelector(`[data-hall-item="${id}"]`);
    if (!target) throw new Error(`no item ${id}`);
    return target;
};

describe('HallCanvas drawing an item as HTML', () => {
    it('mounts the drawing inside a foreignObject the size of the item', () => {
        const { container } = renderBoard();

        const drawn = screen.getByText('Бондар І.');
        const box = drawn.closest('foreignObject');
        expect(box).not.toBeNull();
        expect(box?.getAttribute('width')).toBe('160');
        expect(box?.getAttribute('height')).toBe('80');
        // The patterns follow the prefix: two canvases on a page share none.
        expect(container.querySelector('#canvas-test-grid')).not.toBeNull();
        expect(container.querySelector('#hall-grid')).toBeNull();
    });

    it('names the plan with the label it is given', () => {
        renderBoard();

        expect(screen.getByRole('application', { name: 'Дошка' })).toBeInTheDocument();
    });
});

describe('HallCanvas dragging', () => {
    it('reports one change on release, at the snapped position', () => {
        const { container, props } = renderBoard();
        const svg = screen.getByRole('application');

        fireEvent.pointerDown(grab(container, 'person-1'), {
            button: 0,
            clientX: 100,
            clientY: 100,
            pointerId: 1,
        });
        fireEvent.pointerMove(svg, { clientX: 130, clientY: 117, pointerId: 1 });
        fireEvent.pointerMove(svg, { clientX: 147, clientY: 133, pointerId: 1 });
        fireEvent.pointerUp(svg, { clientX: 147, clientY: 133, pointerId: 1 });

        expect(props.onSelect).toHaveBeenCalledWith('person-1');
        expect(props.onChange).toHaveBeenCalledTimes(1);
        // 40 + 47 = 87 → 80; 40 + 33 = 73 → 80, on the 20 px snap.
        expect(props.onChange).toHaveBeenCalledWith({ ...CARD, x: 80, y: 80 });
    });

    it('selects without moving when the board is not editable', () => {
        const { container, props } = renderBoard({ editable: false });
        const svg = screen.getByRole('application');

        fireEvent.pointerDown(grab(container, 'person-1'), {
            button: 0,
            clientX: 100,
            clientY: 100,
            pointerId: 1,
        });
        fireEvent.pointerMove(svg, { clientX: 200, clientY: 200, pointerId: 1 });
        fireEvent.pointerUp(svg, { clientX: 200, clientY: 200, pointerId: 1 });

        expect(props.onSelect).toHaveBeenCalledWith('person-1');
        expect(props.onChange).not.toHaveBeenCalled();
    });
});

describe('HallCanvas and the keys', () => {
    it('removes the selected item on Delete when the page asked for it', () => {
        const onRemove = vi.fn();
        renderBoard({ selectedId: 'person-1', onRemove });

        fireEvent.keyDown(screen.getByRole('application'), { key: 'Delete' });

        expect(onRemove).toHaveBeenCalledWith('person-1');
    });

    it('does nothing on Delete without `onRemove`, as on the hall', () => {
        const { props } = renderBoard({ selectedId: 'person-1' });

        fireEvent.keyDown(screen.getByRole('application'), { key: 'Backspace' });

        expect(props.onChange).not.toHaveBeenCalled();
        expect(props.onSelect).not.toHaveBeenCalled();
    });
});

describe('HallCanvas without tables', () => {
    it('draws a hall table on paper when no table list is given', () => {
        const planned: HallItem = {
            id: 'wp-1',
            kind: 'workplace',
            x: 0,
            y: 0,
            w: 40,
            h: 40,
            z: 1,
            payload: { planned_code: 's1_1', label_uk: 'Пайка 1_1', station_kind: 'soldering' },
        };
        render(
            <HallCanvas
                items={[planned]}
                selectedId={null}
                editable={false}
                view={VIEW}
                onView={vi.fn()}
                onSelect={vi.fn()}
                onChange={vi.fn()}
            />,
        );

        expect(screen.getByText('s1_1')).toBeInTheDocument();
        expect(screen.getByRole('application', { name: /Схема залу/ })).toBeInTheDocument();
    });
});

const hallItem = (
    id: string,
    kind: HallItem['kind'],
    box: Partial<HallItem>,
    payload: HallItem['payload'] = {},
): HallItem => ({ id, kind, x: 0, y: 0, w: 80, h: 40, z: 1, payload, ...box });

function renderHall(
    items: HallItem[],
    extra: Partial<Parameters<typeof HallCanvas<HallItem>>[0]> = {},
) {
    const props = {
        items,
        selectedId: null,
        editable: true,
        view: VIEW,
        onView: vi.fn(),
        onSelect: vi.fn(),
        onChange: vi.fn(),
        onPoint: vi.fn(),
        ...extra,
    };
    const view = render(<HallCanvas {...props} />);
    return { ...view, props };
}

describe('HallCanvas and its layers («Я-1», «Я-2»)', () => {
    it('picks a locked item and never moves it', () => {
        const { container, props } = renderBoard({ locked: () => true });
        const svg = screen.getByRole('application');

        fireEvent.pointerDown(grab(container, 'person-1'), {
            button: 0,
            clientX: 100,
            clientY: 100,
            pointerId: 1,
        });
        fireEvent.pointerMove(svg, { clientX: 200, clientY: 200, pointerId: 1 });
        fireEvent.pointerUp(svg, { clientX: 200, clientY: 200, pointerId: 1 });

        expect(props.onSelect).toHaveBeenCalledWith('person-1');
        expect(props.onChange).not.toHaveBeenCalled();
    });

    it('draws the layer under and the layer over, neither of them reachable', () => {
        const under = [hallItem('zone-u', 'zone', { w: 400, h: 200, z: 0 }, { label: 'Пайка' })];
        const { container } = renderBoard({
            under: { hall: under },
            over: {
                html: [{ ...CARD, id: 'over-1' }],
                render: () => <span>Над схемою</span>,
                opacity: 0.5,
            },
        });

        const layers = screen.getAllByTestId('passive-layer');
        expect(layers).toHaveLength(2);
        for (const layer of layers) expect(layer).toHaveAttribute('pointer-events', 'none');
        expect(layers[0]?.querySelector('[data-kind="zone"]')).not.toBeNull();
        expect(screen.getByText('Над схемою').closest('[data-testid="passive-layer"]')).toBe(
            layers[1],
        );
        expect(layers[1]).toHaveAttribute('opacity', '0.5');
        // The active layer is still the only thing a press reaches.
        const reachable = [...container.querySelectorAll('[data-hall-item]')].filter(
            (node) => !node.closest('[data-testid="passive-layer"]'),
        );
        expect(reachable.map((node) => node.getAttribute('data-hall-item'))).toEqual(['person-1']);
    });
});

describe('HallCanvas drawing the floor plan («Я-3»)', () => {
    it('draws a wall by its material, a door with its leaf and a window with its glass', () => {
        const { container } = renderHall([
            hallItem('wall-1', 'wall', { w: 400, h: 0 }, { material: 'brick', thickness: 'thin' }),
            hallItem('wall-2', 'wall', { y: 200, w: 400, h: 0 }, {}),
            hallItem('door-1', 'door', { w: 80, h: 0, z: 2 }, { swing: 'right' }),
            hallItem('window-1', 'window', { x: 200, w: 80, h: 0, z: 2 }, {}),
        ]);

        expect(container.querySelector('[data-wall="brick"]')).not.toBeNull();
        // A wall drawn before «Я-3» has no material: it reads as concrete.
        expect(container.querySelector('[data-wall="concrete"]')).not.toBeNull();
        const door = container.querySelector('[data-door="right"]');
        expect(door?.querySelector('path')?.getAttribute('d')).toMatch(/^M 80 0 A 80 80 0 0 1 /);
        expect(container.querySelector('[data-window]')).not.toBeNull();
    });

    it('tints a zone by its colour and names it in the corner with its posts', () => {
        const { container } = renderHall(
            [
                hallItem(
                    'zone-1',
                    'zone',
                    { w: 400, h: 200, z: 0 },
                    { label: 'Пайка', letter: 's', posts: ['solderer'], color: 'amber' },
                ),
            ],
            { postLabel: (code: string) => (code === 'solderer' ? 'Паяльник' : code) },
        );

        expect(container.querySelector('[data-kind="zone"]')).toHaveAttribute('data-tint', 'amber');
        expect(screen.getByText('Пайка · s')).toBeInTheDocument();
        expect(screen.getByText('лише: Паяльник')).toBeInTheDocument();
    });

    it('draws a table two cells by one with its state, an occupied one in its zone’s tint', () => {
        const tables = new Map([
            [
                1,
                {
                    code: 's1_1',
                    label_uk: 'Пайка 1_1',
                    station_kind: 'soldering',
                    is_active: true,
                    binding: { full_name: 'Бондар Ірина' },
                },
            ],
            [2, { code: 's1_2', label_uk: 'Пайка 1_2', station_kind: null, is_active: false }],
        ]);
        const { container } = renderHall(
            [
                hallItem('zone-1', 'zone', { w: 400, h: 200, z: 0 }, { color: 'sky' }),
                hallItem('wp-1', 'workplace', { x: 40, y: 40 }, { workplace_id: 1 }),
                hallItem('wp-2', 'workplace', { x: 160, y: 40 }, { workplace_id: 2 }),
                hallItem('wp-3', 'workplace', { x: 280, y: 40 }, { planned_code: 'p1_1' }),
            ],
            { tables },
        );

        const busy = container.querySelector('[data-reserved]');
        expect(busy).toHaveTextContent('s1_1');
        expect(busy).toHaveTextContent('зараз: Бондар');
        expect(busy?.getAttribute('style')).toContain('var(--p-zone-sky)');
        expect(container.querySelector('[data-table-state="off"]')).toHaveTextContent('вимкнено');
        expect(container.querySelector('[data-table-state="stub"]')).toHaveTextContent(
            'ще немає в книзі залу',
        );
        const box = screen.getByText('s1_1').closest('foreignObject');
        expect([box?.getAttribute('width'), box?.getAttribute('height')]).toEqual(['80', '40']);
    });

    it('draws equipment by its kind and a room as floor inside four walls', () => {
        const { container } = renderHall([
            hallItem('room-1', 'room', { w: 800, h: 400, z: -1 }, { label: 'Цех 1' }),
            hallItem(
                'fixture-1',
                'fixture',
                { w: 40, h: 320 },
                { kind: 'tunnel', label: 'Тунель 1' },
            ),
            hallItem(
                'fixture-2',
                'fixture',
                { x: 100, w: 40, h: 160 },
                { kind: 'belt', label: 'Стрічка' },
            ),
        ]);

        expect(container.querySelector('[data-fixture="tunnel"] polyline')).not.toBeNull();
        expect(container.querySelector('[data-fixture="belt"] line')).toHaveAttribute(
            'stroke-dasharray',
            '6 4',
        );
        expect(
            container.querySelectorAll('[data-kind="room"] [data-wall="concrete"]'),
        ).toHaveLength(4);
        expect(container.querySelector('[data-kind="room"] text')).toHaveTextContent('Цех 1');
    });

    it('reports where a press inside a zone landed, so «Стіл» goes there', () => {
        const { container, props } = renderHall([
            hallItem('zone-1', 'zone', { w: 400, h: 200, z: 0 }, { label: 'Пайка', letter: 's' }),
        ]);

        fireEvent.pointerDown(grab(container, 'zone-1'), {
            button: 0,
            clientX: 121,
            clientY: 59,
            pointerId: 1,
        });

        expect(props.onSelect).toHaveBeenCalledWith('zone-1');
        expect(props.onPoint).toHaveBeenCalledWith(120, 60);
    });

    it('notes the scale in the top corner on its own surface, and leaves it to the sheet on paper', () => {
        const { unmount } = renderHall([]);

        const note = screen.getByTestId('scale-note');
        expect(note).toHaveTextContent('1 клітинка = 0,5 м');
        expect(note).toHaveClass('bg-surface');
        // Top-left: the zoom buttons of every screen sit bottom-right.
        const box = note.closest('foreignObject');
        expect([box?.getAttribute('x'), box?.getAttribute('y')]).toEqual(['8', '8']);
        unmount();

        renderHall([], { scaleNote: false });
        expect(screen.queryByTestId('scale-note')).toBeNull();
    });

    it('names an unnamed fixture by its kind, and draws zone names over the equipment', () => {
        const { container } = renderHall([
            hallItem(
                'zone-u',
                'zone',
                { y: 160, w: 400, h: 200, z: 0 },
                { label: 'Тунель', letter: 'u' },
            ),
            // Across the zone's corner, where its name is written.
            hallItem('fixture-x', 'fixture', { y: 0, w: 240, h: 180 }, { kind: 'other' }),
        ]);

        expect(container.querySelector('[data-fixture="other"]')).toHaveTextContent('Інше');
        const fixture = container.querySelector('[data-fixture="other"]');
        const name = screen.getByText('Тунель · u');
        // Later in the document is higher on the screen.
        expect(fixture?.compareDocumentPosition(name) ?? 0).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    });
});

describe('a table at its own size (the review and the browser look, 17.10.2026)', () => {
    const face = (props: Partial<TableFaceProps>) =>
        render(<TableFace code="s2_8" state="on" monitor={false} {...props} />).container
            .firstElementChild as HTMLElement;
    /** The lines under the code. */
    const linesOf = (card: HTMLElement) => [...card.children].filter((c) => c.tagName === 'SPAN');

    it('keeps the hatch and «вимкнено» on an off table planned by posts, its tint on the border', () => {
        const card = face({ state: 'off', reserved: true, tint: 'amber', short: 'лише: Паяльник' });

        expect(card).toHaveAttribute('data-table-state', 'off');
        expect(card).toHaveAttribute('data-reserved');
        expect(card.getAttribute('style')).toContain('repeating-linear-gradient');
        expect(card.getAttribute('style')).toContain('border-color: var(--p-zone-amber)');
        expect(card.getAttribute('style')).not.toContain('background: var(--p-zone-amber)');
        expect(card).toHaveTextContent('лише: Паяльник');
        expect(card).toHaveTextContent('вимкнено');
    });

    it('keeps «вимкнено» under the person planned at an off table', () => {
        const card = face({
            state: 'off',
            reserved: true,
            tint: 'amber',
            seated: [{ name: 'Бондар Ірина' }],
        });

        expect(card).toHaveTextContent('Бондар');
        expect(card).toHaveTextContent('вимкнено');
    });

    it('never draws more than the code and two lines', () => {
        const card = face({
            state: 'on',
            reserved: true,
            tint: 'sky',
            seated: [{ name: 'Бондар Ірина' }, { name: 'Шевчук Олег' }],
            live: 'Шевчук Олег',
        });

        // The monitor mark is absent; the code, the chip, «зараз».
        expect(linesOf(card)).toHaveLength(3);
        expect(card).toHaveTextContent('зараз: Шевчук');
        // 12 px code and two 11 px lines: 36 px inside a 40 px box.
        expect(card.innerHTML).toContain('leading-[12px]');
        expect(card.innerHTML).toContain('leading-[11px]');
    });

    it('writes the stub’s caption whole over two lines, and a short word under a person', () => {
        const alone = face({ state: 'stub', code: 'p1_1' });
        const caption = alone.querySelector('[data-state-words]');
        expect(caption).toHaveTextContent('ще немає в книзі залу');
        expect(caption).toHaveClass('line-clamp-2');
        expect(caption).not.toHaveClass('truncate');

        const planned = face({ state: 'stub', code: 'p1_2', seated: [{ name: 'Бондар Ірина' }] });
        expect(planned.querySelector('[data-state-words]')).toHaveTextContent('заготовка');
    });
});

/**
 * «И-6i»: the wheel over the plan only zooms. React's `onWheel` is passive,
 * so the page scrolled under every turn; the native listener must cancel it.
 */
describe('HallCanvas and the mouse wheel («И-6i»)', () => {
    const turn = (svg: Element, deltaY: number, init: WheelEventInit = {}) => {
        const event = new WheelEvent('wheel', {
            deltaY,
            clientX: 100,
            clientY: 50,
            cancelable: true,
            bubbles: true,
            ...init,
        });
        svg.dispatchEvent(event);
        return event;
    };
    const views = (onView: unknown) =>
        (onView as { mock: { calls: [HallView][] } }).mock.calls.map((call) => call[0]);

    it('cancels the page scroll and zooms in on a turn away from the reader', () => {
        const { props } = renderBoard();
        const event = turn(screen.getByRole('application', { name: 'Дошка' }), -100);

        expect(event.defaultPrevented).toBe(true);
        const [next] = views(props.onView);
        expect(next?.scale).toBeGreaterThan(1);
        // The point under the cursor stays under it.
        expect((next?.x ?? 0) + 100 / (next?.scale ?? 1)).toBeCloseTo(100);
        expect((next?.y ?? 0) + 50 / (next?.scale ?? 1)).toBeCloseTo(50);
    });

    it('zooms out on a turn towards the reader, and a trackpad pinch the same way', () => {
        const { props } = renderBoard();
        const svg = screen.getByRole('application', { name: 'Дошка' });
        const out = turn(svg, 100);
        const pinch = turn(svg, -3, { ctrlKey: true });

        expect(out.defaultPrevented).toBe(true);
        expect(pinch.defaultPrevented).toBe(true);
        const [first, second] = views(props.onView);
        expect(first?.scale).toBeLessThan(1);
        // Each step starts from the last one, not from the view the page drew.
        expect(second?.scale).toBeCloseTo(1);
    });

    it('lets go of the listener when the plan goes', () => {
        const { props, unmount } = renderBoard();
        const svg = screen.getByRole('application', { name: 'Дошка' });
        unmount();
        const event = turn(svg, -100);

        expect(event.defaultPrevented).toBe(false);
        expect(props.onView).not.toHaveBeenCalled();
    });
});
