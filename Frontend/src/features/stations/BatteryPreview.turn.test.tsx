import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { useImperativeHandle, type Ref } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ModelTurn } from '@/features/catalog-media/ModelViewer';

import BatteryPreview from './BatteryPreview';

/**
 * «Р-27z-3»: a finger on a card's model. The viewer is replaced (jsdom has no
 * WebGL) by one that reports every turn it was asked for.
 */
const turned = vi.fn<(url: string, dx: number) => void>();
vi.mock('@/features/catalog-media/ModelViewer', () => ({
    default: function Viewer({
        ref,
        url,
        still,
    }: {
        ref?: Ref<ModelTurn>;
        url: string;
        still?: string;
    }) {
        useImperativeHandle(ref, () => ({ turnBy: (dx: number) => turned(url, dx) }), [url]);
        return (
            <div data-testid="model-viewer" data-still={still ?? ''}>
                {url}
            </div>
        );
    },
}));

const MODEL = { photo: null, model3d: 'abc', model3d_thumb: 'th1' };
const PHOTO = { photo: 'p1', model3d: null, model3d_thumb: null };
const NAME = '13S4P Ebike';
const URL = '/api/v1/catalog/battery/7/model3d?v=abc';
const STILL = '/api/v1/catalog/battery/7/model3d/thumb?v=th1';

const button = (name = NAME) =>
    screen.getByRole('button', { name: `Відкрити на весь екран: ${name}` });
const dialog = () => screen.queryByRole('dialog');

/** A press that travels through `points` and is let go, with the click a browser sends after it. */
function drag(target: HTMLElement, points: [[number, number], ...[number, number][]]) {
    const [first, ...rest] = points;
    fireEvent.pointerDown(target, { pointerId: 1, clientX: first[0], clientY: first[1] });
    for (const [clientX, clientY] of rest) {
        fireEvent.pointerMove(target, { pointerId: 1, clientX, clientY });
    }
    fireEvent.pointerUp(target, { pointerId: 1 });
    fireEvent.click(target, { detail: 1 });
}

const total = (url = URL) =>
    turned.mock.calls.filter(([of]) => of === url).reduce((sum, [, dx]) => sum + dx, 0);

beforeEach(() => turned.mockClear());

describe('a finger on the model beside a card («Р-27z-3»)', () => {
    it('turns the model in place on a sideways drag and does not open the whole screen', async () => {
        render(<BatteryPreview batteryId={7} name={NAME} media={MODEL} fill />);
        await screen.findByTestId('model-viewer');

        drag(button(), [
            [100, 50],
            [112, 52],
            [160, 58],
        ]);
        expect(total()).toBe(60);
        expect(dialog()).toBeNull();
    });

    it('takes a press that moved under 8 px as a tap: the whole screen, as before', async () => {
        render(<BatteryPreview batteryId={7} name={NAME} media={MODEL} fill />);
        await screen.findByTestId('model-viewer');

        drag(button(), [
            [100, 50],
            [105, 55],
        ]);
        expect(turned).not.toHaveBeenCalled();
        expect(
            within(screen.getByRole('dialog', { name: NAME })).getByTestId('model-viewer'),
        ).toBeInTheDocument();
    });

    it('leaves an up-and-down drag to the list, even when it drifts sideways later', async () => {
        render(<BatteryPreview batteryId={7} name={NAME} media={MODEL} fill />);
        await screen.findByTestId('model-viewer');
        expect(button()).toHaveClass('touch-pan-y');

        drag(button(), [
            [100, 50],
            [103, 70],
            [180, 90],
        ]);
        expect(turned).not.toHaveBeenCalled();
        expect(dialog()).toBeNull();
    });

    it('opens from the keyboard and on the next tap after a drag', async () => {
        render(<BatteryPreview batteryId={7} name={NAME} media={MODEL} fill />);
        await screen.findByTestId('model-viewer');
        // A finger's drag ends without a click at all.
        fireEvent.pointerDown(button(), { pointerId: 1, clientX: 100, clientY: 50 });
        fireEvent.pointerMove(button(), { pointerId: 1, clientX: 140, clientY: 50 });
        fireEvent.pointerUp(button(), { pointerId: 1 });

        fireEvent.click(button(), { detail: 0 });
        expect(dialog()).toBeInTheDocument();
        fireEvent.click(
            within(screen.getByRole('dialog')).getByRole('button', { name: 'Закрити' }),
        );

        drag(button(), [[100, 50]]);
        expect(dialog()).toBeInTheDocument();
    });

    it('hands the viewer the model’s picture to stand in the box until the model is ready', async () => {
        render(<BatteryPreview batteryId={7} name={NAME} media={MODEL} fill />);
        expect(await screen.findByTestId('model-viewer')).toHaveAttribute('data-still', STILL);
    });

    it('keeps one turned model: the other card goes back to its picture, and a drag wakes it', async () => {
        render(
            <>
                <BatteryPreview batteryId={7} name={NAME} media={MODEL} fill />
                <BatteryPreview
                    batteryId={8}
                    name="10S2P"
                    media={{ ...MODEL, model3d: 'def', model3d_thumb: 'th2' }}
                    fill
                />
            </>,
        );
        expect(await screen.findAllByTestId('model-viewer')).toHaveLength(2);

        drag(button(), [
            [100, 50],
            [140, 50],
        ]);
        expect(screen.getAllByTestId('model-viewer')).toHaveLength(1);
        expect(screen.getByTestId('model-viewer')).toHaveTextContent(URL);
        expect(
            document.querySelector('img[src="/api/v1/catalog/battery/8/model3d/thumb?v=th2"]'),
        ).toBeInTheDocument();

        drag(button('10S2P'), [
            [100, 50],
            [140, 50],
        ]);
        expect(screen.getAllByTestId('model-viewer')).toHaveLength(1);
        expect(screen.getByTestId('model-viewer')).toHaveTextContent('battery/8/model3d?v=def');
    });

    it('a parked card opens whole on a tap, and the next scan brings its model back', async () => {
        const cards = (scan: number) => (
            <>
                <BatteryPreview batteryId={7} name={NAME} media={MODEL} fill closeOn={scan} />
                <BatteryPreview
                    batteryId={8}
                    name="10S2P"
                    media={{ ...MODEL, model3d: 'def', model3d_thumb: 'th2' }}
                    fill
                />
            </>
        );
        const { rerender } = render(cards(1));
        await screen.findAllByTestId('model-viewer');
        drag(button('10S2P'), [
            [100, 50],
            [140, 50],
        ]);
        expect(screen.getAllByTestId('model-viewer')).toHaveLength(1);

        act(() => rerender(cards(2)));
        expect(screen.getAllByTestId('model-viewer')).toHaveLength(2);

        drag(button('10S2P'), [
            [100, 50],
            [140, 50],
        ]);
        drag(button(), [[100, 50]]);
        expect(
            within(screen.getByRole('dialog', { name: NAME })).getByTestId('model-viewer'),
        ).toHaveTextContent(URL);
    });

    it('leaves a photograph as it was: every press opens it', () => {
        render(<BatteryPreview batteryId={7} name={NAME} media={PHOTO} fill />);
        drag(button(), [
            [100, 50],
            [140, 50],
        ]);
        expect(dialog()).toBeInTheDocument();
    });
});
