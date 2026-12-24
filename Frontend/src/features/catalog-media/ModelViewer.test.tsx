import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Mesh, Object3D } from 'three';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ModelScene } from './useModelScene';

vi.mock('./useModelScene', () => ({ useModelScene: vi.fn() }));

const { useModelScene } = await import('./useModelScene');

import ModelViewer, { type ModelTurn } from './ModelViewer';

const setLayerHidden = vi.fn();
const showAll = vi.fn();
const hideAll = vi.fn();
const goHome = vi.fn();
const refit = vi.fn();
const turnBy = vi.fn();
const setPartStates = vi.fn();

function aGroup(code: string, label: string, parts: number) {
    const objects: Object3D[] = [];
    for (let index = 0; index < parts; index += 1) objects.push(new Mesh());
    return { code, label, objects };
}

/**
 * The scene as the component sees it.
 *
 * jsdom has no WebGL context, so the hook is replaced wholesale rather than
 * stubbed at the three.js level: what this file is about is the panel around
 * the canvas — the switches, the counts and the three sentences that stand in
 * for the model when there is nothing to show.
 */
function aScene(over: Partial<ModelScene> = {}): ModelScene {
    return {
        status: 'ready',
        error: null,
        warning: null,
        groups: [aGroup('cells', 'Комірки 21700', 2), aGroup('holder', 'Холдер', 1)],
        hidden: new Set<string>(),
        shown: 3,
        total: 3,
        unplaced: 0,
        unknownParts: 0,
        setLayerHidden,
        showAll,
        hideAll,
        goHome,
        refit,
        turnBy,
        parts: [],
        stageViews: null,
        setPartStates,
        setSelection: vi.fn(),
        setLayerOverrides: vi.fn(),
        ...over,
    };
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('the model on a catalogue card', () => {
    it('draws one switch per layer, named the way the shop names it', () => {
        vi.mocked(useModelScene).mockReturnValue(aScene());
        render(<ModelViewer url="/api/v1/catalog/battery/12/model3d?v=aaa" />);

        expect(screen.getByRole('switch', { name: /Комірки 21700/ })).toBeChecked();
        expect(screen.getByRole('switch', { name: /Холдер/ })).toBeChecked();
    });

    it('reports a switched-off layer to the scene rather than hiding it itself', async () => {
        vi.mocked(useModelScene).mockReturnValue(aScene());
        render(<ModelViewer url="/model" />);

        await userEvent.click(screen.getByRole('switch', { name: /Холдер/ }));

        expect(setLayerHidden).toHaveBeenCalledWith('holder', true);
    });

    it('counts the parts on screen, not the layers', () => {
        vi.mocked(useModelScene).mockReturnValue(
            aScene({ hidden: new Set(['cells']), shown: 1, total: 3 }),
        );
        render(<ModelViewer url="/model" />);

        expect(screen.getByText(/Показано/)).toHaveTextContent('Показано 1 із 3 деталей');
        expect(screen.getByRole('switch', { name: /Комірки 21700/ })).not.toBeChecked();
    });

    it('says the device took the 3D context away, and what to do about it', () => {
        // Not «щось пішло не так»: a wall tablet under memory pressure drops
        // the context, and the repair is closing other tabs.
        vi.mocked(useModelScene).mockReturnValue(aScene({ status: 'lost' }));
        render(<ModelViewer url="/model" />);

        expect(screen.getByText(/Пристрій вимкнув 3D-перегляд/)).toBeInTheDocument();
        expect(screen.queryByRole('switch')).toBeNull();
    });

    it('shows the load failure as the sentence the scene produced', () => {
        const sentence = 'Модель не відкрилася. Перевірте зв’язок і відкрийте картку ще раз.';
        vi.mocked(useModelScene).mockReturnValue(aScene({ status: 'failed', error: sentence }));
        render(<ModelViewer url="/model" />);

        expect(screen.getByText(sentence)).toBeInTheDocument();
    });

    it('stands the card’s picture in the box until the model is ready, and after a failure («Р-27z-3»)', () => {
        const still = (container: HTMLElement) => container.querySelector('img[src="/thumb"]');
        vi.mocked(useModelScene).mockReturnValue(aScene({ status: 'loading' }));
        const { container, rerender } = render(<ModelViewer url="/model" bare still="/thumb" />);
        expect(still(container)).toBeInTheDocument();
        expect(screen.queryByText('Модель відкривається')).toBeNull();

        const sentence = 'Модель не відкрилася.';
        vi.mocked(useModelScene).mockReturnValue(aScene({ status: 'failed', error: sentence }));
        rerender(<ModelViewer url="/model" bare still="/thumb" />);
        expect(still(container)).toBeInTheDocument();
        expect(screen.queryByText(sentence)).toBeNull();

        // Whole screen: the reason in words.
        rerender(<ModelViewer url="/model" still="/thumb" />);
        expect(still(container)).toBeNull();
        expect(screen.getByText(sentence)).toBeInTheDocument();

        vi.mocked(useModelScene).mockReturnValue(aScene());
        rerender(<ModelViewer url="/model" bare still="/thumb" />);
        expect(still(container)).toBeNull();
    });

    it('lends the card the turn of its scene («Р-27z-3»)', () => {
        vi.mocked(useModelScene).mockReturnValue(aScene());
        let lent: ModelTurn | null = null;
        render(
            <ModelViewer
                url="/model"
                ref={(turn) => {
                    lent = turn;
                }}
            />,
        );
        (lent as ModelTurn | null)?.turnBy(12);
        expect(turnBy).toHaveBeenCalledWith(12);
    });

    it('offers no controls while the model is still opening', () => {
        vi.mocked(useModelScene).mockReturnValue(aScene({ status: 'loading' }));
        render(<ModelViewer url="/model" />);

        expect(screen.getByText('Модель відкривається')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Початковий вигляд' })).toBeNull();
    });

    it('names the parts no switch governs instead of leaving them on screen unexplained', () => {
        vi.mocked(useModelScene).mockReturnValue(aScene({ unplaced: 4 }));
        render(<ModelViewer url="/model" />);

        expect(screen.getByText(/4 деталей не належать жодному шару/)).toBeInTheDocument();
    });

    it('shows «Інше» as a switch and says how many parts have no group («Ж-2c»)', () => {
        vi.mocked(useModelScene).mockReturnValue(
            aScene({
                groups: [aGroup('cells', 'Комірки 21700', 2), aGroup('other', 'Інше', 3)],
                total: 5,
                shown: 5,
                unknownParts: 2,
            }),
        );
        render(<ModelViewer url="/model" />);

        expect(screen.getByRole('switch', { name: /Інше/ })).toBeChecked();
        expect(
            screen.getByText(
                '2 деталей без групи - назвіть їх у CAD або перейменуйте на екрані «Налаштування моделі»',
            ),
        ).toBeInTheDocument();
    });

    it('says nothing about parts without a group when every part has one', () => {
        vi.mocked(useModelScene).mockReturnValue(aScene());
        render(<ModelViewer url="/model" />);

        expect(screen.queryByText(/без групи/)).toBeNull();
    });

    it('says the colours cannot be trusted, and still shows the model', () => {
        // The white-pack fault of docs/3d-models.md: every texture refused,
        // the geometry fine. Hiding the model would take away the one thing
        // that still works — the shape and the part count.
        const sentence = 'Текстури не завантажилися - колір деталей несправжній.';
        vi.mocked(useModelScene).mockReturnValue(aScene({ warning: sentence }));
        render(<ModelViewer url="/model" />);

        expect(screen.getByText(sentence)).toBeInTheDocument();
        expect(screen.getByRole('switch', { name: /Комірки 21700/ })).toBeInTheDocument();
    });

    it('takes the box height it is given and keeps the compact shape («У-4c»)', () => {
        vi.mocked(useModelScene).mockReturnValue(aScene());
        render(<ModelViewer url="/model" compact heightClass="h-[clamp(224px,45vh,420px)]" />);

        const box = screen.getByLabelText('Тривимірна модель').parentElement;
        expect(box).toHaveClass('h-[clamp(224px,45vh,420px)]');
        expect(box).not.toHaveClass('h-56');
        expect(screen.queryByRole('switch')).toBeNull();
        expect(screen.queryByRole('button', { name: 'Початковий вигляд' })).toBeNull();
    });

    it('falls back to its own heights without a height class', () => {
        vi.mocked(useModelScene).mockReturnValue(aScene());
        const { unmount } = render(<ModelViewer url="/model" compact />);
        expect(screen.getByLabelText('Тривимірна модель').parentElement).toHaveClass('h-56');
        unmount();

        render(<ModelViewer url="/model" />);
        expect(screen.getByLabelText('Тривимірна модель').parentElement).toHaveClass('h-72');
    });

    it('puts the camera back where it started', async () => {
        vi.mocked(useModelScene).mockReturnValue(aScene());
        render(<ModelViewer url="/model" />);

        await userEvent.click(screen.getByRole('button', { name: 'Початковий вигляд' }));

        expect(goHome).toHaveBeenCalled();
    });
});

/**
 * A station's model («Р-25g-c»): three layers, four parts, and the views the
 * stamp writes into the root, in the defaults' own order.
 */
const STAGE_VIEWS = {
    assembly: { cells: 'shown', holder: 'shown', weld_strip: 'hidden' },
    welding: { weld_strip: 'shown', cells: 'shown', holder: 'ghost' },
    soldering: { weld_strip: 'shown', cells: 'ghost', holder: 'ghost' },
    testing: { weld_strip: 'shown', cells: 'shown', holder: 'shown' },
} as const;

function aStationScene(over: Partial<ModelScene> = {}): ModelScene {
    return aScene({
        groups: [
            aGroup('weld_strip', 'Нікелева стрічка', 1),
            aGroup('cells', 'Комірки 21700', 2),
            aGroup('holder', 'Холдер', 1),
        ],
        parts: [
            { pid: 1, layer: 'cells', name: 'Комірка з датчиком' },
            // The stamp gives a part no rule named its layer's label.
            { pid: 2, layer: 'cells', name: 'Комірки 21700' },
            { pid: 3, layer: 'holder', name: 'Холдер верхній' },
            { pid: 4, layer: 'weld_strip', name: 'Майданчик зварювання' },
        ],
        stageViews: STAGE_VIEWS,
        ...over,
    });
}

const lastStates = () => setPartStates.mock.lastCall?.[0] as ReadonlyMap<number, string>;
const lastOptions = () => vi.mocked(useModelScene).mock.lastCall?.[0];

describe('the model on a station, in its stage view («Р-25g-c»)', () => {
    it('opens in the welding view, names the shown layers and toggles the whole product', async () => {
        vi.mocked(useModelScene).mockReturnValue(aStationScene());
        render(<ModelViewer url="/model" compact stage="welding" />);

        expect(Object.fromEntries(lastStates())).toEqual({
            1: 'shown',
            2: 'shown',
            3: 'ghost',
            4: 'shown',
        });
        expect(
            screen.getByText('Вигляд «Зварювання»: Нікелева стрічка · Комірки 21700'),
        ).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Увесь виріб' }));
        expect(lastStates().size).toBe(0);
        expect(screen.getByText('Увесь виріб: показано всі деталі')).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Вигляд зварювання' }));
        expect(lastStates().get(3)).toBe('ghost');
        expect(screen.getByRole('button', { name: 'Увесь виріб' })).toBeInTheDocument();
    });

    it('is the model alone beside a card, and framed afresh on the whole screen («Р-27x»)', async () => {
        vi.mocked(useModelScene).mockReturnValue(aStationScene());
        const beside = <ModelViewer url="/model" compact fill bare stage="welding" />;
        const whole = <ModelViewer url="/model" compact fill stage="welding" />;
        const { rerender } = render(beside);

        // The table's view, without the lines that took the model's height.
        expect(lastStates().get(3)).toBe('ghost');
        expect(screen.queryByRole('button', { name: 'Увесь виріб' })).toBeNull();
        expect(screen.queryByText(/Вигляд «Зварювання»/)).toBeNull();
        expect(refit).not.toHaveBeenCalled();

        rerender(whole);
        expect(refit).toHaveBeenCalledTimes(1);
        await userEvent.click(screen.getByRole('button', { name: 'Увесь виріб' }));
        expect(lastStates().size).toBe(0);

        // Back beside the card: the table's own view again, framed for the small box.
        rerender(beside);
        expect(refit).toHaveBeenCalledTimes(2);
        expect(lastStates().get(3)).toBe('ghost');
    });

    it.each([
        ['assembly', 'Вигляд збірки', 'Вигляд «Збірка»: Комірки 21700 · Холдер'],
        ['welding', 'Вигляд зварювання', 'Вигляд «Зварювання»: Нікелева стрічка · Комірки 21700'],
        ['soldering', 'Вигляд пайки', 'Вигляд «Паяння»: Нікелева стрічка'],
    ] as const)('names the way back to the %s view', async (stage, back, legend) => {
        vi.mocked(useModelScene).mockReturnValue(aStationScene());
        render(<ModelViewer url="/model" compact stage={stage} />);

        expect(screen.getByText(legend)).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Увесь виріб' }));
        expect(screen.getByRole('button', { name: back })).toBeInTheDocument();
    });

    it('shows the whole product and nothing more for testing or a file without views', () => {
        vi.mocked(useModelScene).mockReturnValue(aStationScene());
        const { unmount } = render(<ModelViewer url="/model" compact stage="testing" />);
        expect(screen.queryByRole('button', { name: 'Увесь виріб' })).toBeNull();
        expect(screen.queryByText(/^Вигляд «/)).toBeNull();
        unmount();

        vi.mocked(useModelScene).mockReturnValue(aStationScene({ stageViews: null }));
        render(<ModelViewer url="/model" compact stage="welding" />);
        expect(screen.queryByRole('button', { name: 'Увесь виріб' })).toBeNull();
        expect(screen.queryByText(/^Вигляд «/)).toBeNull();
        expect(setPartStates).not.toHaveBeenCalled();
    });

    it('asks the scene for no picks without a stage, so the panel is unchanged', () => {
        vi.mocked(useModelScene).mockReturnValue(aStationScene());
        render(<ModelViewer url="/model" compact />);

        expect(lastOptions()?.onPick).toBeUndefined();
        expect(setPartStates).not.toHaveBeenCalled();
        expect(screen.queryByRole('button', { name: 'Увесь виріб' })).toBeNull();
    });

    it('names a touched part and its layer for six seconds', () => {
        vi.useFakeTimers();
        try {
            vi.mocked(useModelScene).mockReturnValue(aStationScene());
            render(<ModelViewer url="/model" compact stage="welding" />);
            const label = document.querySelector('[aria-live="polite"]');
            expect(label).not.toBeNull();
            expect(label).toBeEmptyDOMElement();

            act(() => lastOptions()?.onPick?.(4));
            expect(label).toHaveTextContent('Майданчик зварювання · Нікелева стрічка');

            act(() => {
                vi.advanceTimersByTime(5_900);
            });
            expect(label).toHaveTextContent('Майданчик зварювання');
            act(() => {
                vi.advanceTimersByTime(200);
            });
            expect(label).toBeEmptyDOMElement();

            // A part no rule named: the layer alone, never the label twice.
            act(() => lastOptions()?.onPick?.(2));
            expect(label).toHaveTextContent(/^Комірки 21700$/);

            act(() => lastOptions()?.onPick?.(null));
            expect(label).toBeEmptyDOMElement();
        } finally {
            vi.useRealTimers();
        }
    });
});
