import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Mesh, Object3D } from 'three';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ModelScene } from './useModelScene';

vi.mock('./useModelScene', () => ({ useModelScene: vi.fn() }));

const { useModelScene } = await import('./useModelScene');

import ModelViewer from './ModelViewer';

const setLayerHidden = vi.fn();
const showAll = vi.fn();
const hideAll = vi.fn();
const goHome = vi.fn();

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
        parts: [],
        setPartStates: vi.fn(),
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
                '2 деталей без групи — назвіть їх у CAD або дочекайтесь перейменування у переглядачі',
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
        const sentence = 'Текстури не завантажилися — колір деталей несправжній.';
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
