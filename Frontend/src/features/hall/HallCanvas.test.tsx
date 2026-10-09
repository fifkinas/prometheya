import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { HallItem } from '@/api/production.api';
import HallCanvas from './HallCanvas';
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
