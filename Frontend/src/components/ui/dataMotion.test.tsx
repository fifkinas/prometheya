import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ROW_ENTER_CLEAR_MS, useEnteringRows } from '@/hooks/useEnteringRows';

import { Button } from './Button';
import { CHIP_SWAP_MS, ChipSwap } from './ChipSwap';
import { Collapsible } from './Collapsible';
import { Meter } from './Meter';
import { ROLL_MS, RollingFigure } from './RollingFigure';
import { StatCard } from './StatCard';

/**
 * «Р-27i» pass i-3: data and the press (sentence 4 of «Рух», docs/frontend.md
 * — a figure that changed shows that it changed; a figure that did not change
 * does not move). Held here for every entry the pass adds: never on the first
 * render, never on a refetch that changed nothing, the class gone once it has
 * run, and under reduced motion the first frame after the change is the
 * settled one — no motion class, the final text, the final box.
 */

let originalMatchMedia: typeof window.matchMedia;
beforeEach(() => {
    originalMatchMedia = window.matchMedia;
    window.localStorage.clear();
});
afterEach(() => {
    window.matchMedia = originalMatchMedia;
    vi.useRealTimers();
});
function reduceMotion() {
    window.matchMedia = (query: string) => {
        const list = originalMatchMedia(query);
        Object.defineProperty(list, 'matches', {
            value: query.includes('prefers-reduced-motion'),
        });
        return list;
    };
}

const css = readFileSync(resolve(process.cwd(), 'src/index.css'), 'utf-8');
const rule = (selector: string) =>
    new RegExp(`${selector.replace(/[.[\]]/g, (c) => `\\${c}`)}\\s*\\{([^}]*)\\}`).exec(css)?.[1];
const ROLLING = '.figure-roll-cell';

describe('RollingFigure — the digit roll', () => {
    it('draws the value as it is on the first render: never on load, never from zero', () => {
        const { container } = render(<RollingFigure value={214} />);
        expect(container.textContent).toBe('214');
        expect(container.querySelector(ROLLING)).toBeNull();
    });

    it('rolls only the digits that changed, the new one from below when the figure grew', () => {
        const { container, rerender } = render(<RollingFigure value={214} />);
        rerender(<RollingFigure value={215} />);

        const cells = container.querySelectorAll(ROLLING);
        expect(cells).toHaveLength(1);
        expect(cells[0]).toHaveAttribute('data-roll', 'up');
        expect(cells[0]?.querySelector('.roll-in-up')).toHaveTextContent('5');
        expect(cells[0]?.querySelector('.roll-out')).toHaveTextContent('4');
        // The new value from the first frame: the reader hears it once, and
        // the columns are hidden from it.
        expect(screen.getByText('215')).toHaveClass('sr-only');
        expect(container.querySelector('.figure-roll')).toHaveAttribute('aria-hidden', 'true');
    });

    it('rolls down when the figure fell, and a new leading digit enters from nothing', () => {
        const { container, rerender } = render(<RollingFigure value={100} />);
        rerender(<RollingFigure value={99} />);
        expect(container.querySelector(ROLLING)).toHaveAttribute('data-roll', 'down');

        rerender(<RollingFigure value={100} />);
        const lead = container.querySelector(ROLLING);
        expect(lead?.querySelector('.roll-in-up')).toHaveTextContent('1');
        expect(lead?.querySelector('.roll-out')).toBeNull();
    });

    it('settles into the bare text once the roll has run', () => {
        vi.useFakeTimers();
        const { container, rerender } = render(<RollingFigure value={7} />);
        rerender(<RollingFigure value={8} />);
        expect(container.querySelector(ROLLING)).not.toBeNull();
        act(() => {
            vi.advanceTimersByTime(ROLL_MS);
        });
        expect(container.querySelector(ROLLING)).toBeNull();
        expect(container.textContent).toBe('8');
    });

    it('a refetch that brings the same value moves nothing', () => {
        const { container, rerender } = render(<RollingFigure value={42} />);
        rerender(<RollingFigure value={42} />);
        expect(container.querySelector(ROLLING)).toBeNull();
    });

    it('keeps the separators still («1,8 %» → «1,9 %»)', () => {
        const percent = (n: number) => `${n.toLocaleString('uk-UA')} %`;
        const { container, rerender } = render(<RollingFigure value={1.8} format={percent} />);
        rerender(<RollingFigure value={1.9} format={percent} />);
        expect(container.querySelectorAll(ROLLING)).toHaveLength(1);
        expect(screen.getByText('1,9 %')).toHaveClass('sr-only');
    });

    it('under reduced motion the first frame after the change is the settled one', () => {
        reduceMotion();
        const { container, rerender } = render(<RollingFigure value={214} />);
        rerender(<RollingFigure value={215} />);
        expect(container.querySelector(ROLLING)).toBeNull();
        expect(container.textContent).toBe('215');
    });

    it('rolls for 320 ms on the house curve, clipped by its column, and never under reduced motion', () => {
        expect(rule('.roll-in-up')).toContain('var(--dur-3)');
        expect(rule('.roll-in-up')).toContain('var(--ease-swift)');
        expect(rule('.figure-roll-cell')).toContain('clip-path: inset(0)');
        expect(css).toMatch(
            /prefers-reduced-motion: reduce\)\s*\{\s*\.roll-in-up,\s*\.roll-in-down,\s*\.roll-out,/,
        );
    });
});

function LiveList({ keys }: { keys: readonly number[] | null }) {
    const entering = useEnteringRows(keys);
    return (
        <ul>
            {(keys ?? []).map((key) => (
                <li
                    key={key}
                    data-testid={`row-${String(key)}`}
                    className={entering.has(key) ? 'row-enter' : ''}
                >
                    {key}
                </li>
            ))}
        </ul>
    );
}

describe('useEnteringRows — a new live row', () => {
    it('enters only when it arrives while the list is on screen', () => {
        const { rerender } = render(<LiveList keys={[1, 2]} />);
        expect(screen.getByTestId('row-1')).not.toHaveClass('row-enter');

        rerender(<LiveList keys={[3, 1, 2]} />);
        expect(screen.getByTestId('row-3')).toHaveClass('row-enter');
        expect(screen.getByTestId('row-1')).not.toHaveClass('row-enter');
    });

    it('a refetch never replays an entry, and a reorder brings nothing new', () => {
        const { rerender } = render(<LiveList keys={[1, 2]} />);
        rerender(<LiveList keys={[1, 2]} />);
        rerender(<LiveList keys={[2, 1]} />);
        expect(document.querySelector('.row-enter')).toBeNull();
    });

    it('the first read after a wait is the load, not news', () => {
        const { rerender } = render(<LiveList keys={null} />);
        rerender(<LiveList keys={[1, 2]} />);
        expect(document.querySelector('.row-enter')).toBeNull();
        rerender(<LiveList keys={[1, 2, 3]} />);
        expect(screen.getByTestId('row-3')).toHaveClass('row-enter');
    });

    it('drops the class after the flash it carries, so a later change can flash the row again', () => {
        vi.useFakeTimers();
        const { rerender } = render(<LiveList keys={[1]} />);
        rerender(<LiveList keys={[1, 2]} />);
        expect(screen.getByTestId('row-2')).toHaveClass('row-enter');
        act(() => {
            vi.advanceTimersByTime(ROW_ENTER_CLEAR_MS);
        });
        expect(screen.getByTestId('row-2')).not.toHaveClass('row-enter');
    });

    it('enters 8 px from above at 0.35 in 200 ms with the existing flash, after `data-flash`', () => {
        expect(rule('.row-enter')).toContain('row-enter var(--dur-2) var(--ease-swift) backwards');
        expect(rule('.row-enter')).toContain('row-flash 0.6s');
        expect(css).toMatch(
            /@keyframes row-enter\s*\{\s*from\s*\{\s*opacity: 0\.35;\s*transform: translateY\(calc\(-1 \* var\(--shift-1\)\)\);/,
        );
        expect(css.indexOf('.row-enter {')).toBeGreaterThan(css.indexOf('[data-flash="true"]'));
    });

    it('under reduced motion nothing enters', () => {
        reduceMotion();
        const { rerender } = render(<LiveList keys={[1]} />);
        rerender(<LiveList keys={[1, 2]} />);
        expect(screen.getByTestId('row-2')).not.toHaveClass('row-enter');
    });
});

describe('ChipSwap — a status chip cross-fades', () => {
    const chip = (word: string) => (
        <ChipSwap swapKey={word}>
            <span>{word}</span>
        </ChipSwap>
    );

    it('stands still on the first render and when it says the same thing again', () => {
        const { rerender } = render(chip('Відкрито'));
        rerender(chip('Відкрито'));
        expect(document.querySelector('.chip-in, .chip-out')).toBeNull();
    });

    it('fades the new chip in over the old one fading out, 120 ms, then drops the old', () => {
        vi.useFakeTimers();
        const { rerender } = render(chip('Відкрито'));
        rerender(chip('Звіти здано остаточно'));

        expect(screen.getByText('Звіти здано остаточно').parentElement).toHaveClass('chip-in');
        const leaving = screen.getByText('Відкрито').parentElement;
        expect(leaving).toHaveClass('chip-out');
        expect(leaving).toHaveAttribute('aria-hidden', 'true');

        act(() => {
            vi.advanceTimersByTime(CHIP_SWAP_MS);
        });
        expect(screen.queryByText('Відкрито')).not.toBeInTheDocument();
        expect(screen.getByText('Звіти здано остаточно').parentElement).not.toHaveClass('chip-in');
        expect(rule('.chip-in')).toContain('var(--dur-1)');
    });

    it('under reduced motion the new chip simply stands there', () => {
        reduceMotion();
        const { rerender } = render(chip('Відкрито'));
        rerender(chip('Звіти здано остаточно'));
        expect(screen.queryByText('Відкрито')).not.toBeInTheDocument();
        expect(document.querySelector('.chip-in, .chip-out')).toBeNull();
    });
});

describe('Meter — grows by scaleX', () => {
    it('stands at its value on the first paint and moves by a transform transition', () => {
        const { rerender } = render(
            <Meter label="Диск" value={40} valueText="40%" tone="success" />,
        );
        const fill = () => screen.getByRole('meter').firstElementChild as HTMLElement;
        expect(fill()).toHaveClass('meter-fill');
        expect(fill().style.transform).toBe('scaleX(0.4)');
        expect(fill().style.width).toBe('');

        rerender(<Meter label="Диск" value={60} valueText="60%" tone="success" />);
        expect(fill().style.transform).toBe('scaleX(0.6)');
        expect(rule('.meter-fill')).toContain('transition: transform var(--dur-3)');
        expect(rule('.meter-fill')).toContain('transform-origin: left center');
        // Reduced motion: no transition at all, not one collapsed to 0.01 ms.
        expect(css).toMatch(/\.meter-fill\s*\{\s*transition: none;/);
    });
});

describe('Collapsible — opens by its grid rows', () => {
    const fold = () => (
        <Collapsible title="Ставки" storageKey="fold_motion">
            <p>Вміст</p>
        </Collapsible>
    );
    const body = () => document.getElementById('fold_motion-body')!;

    it('unfolds in 200 ms when pressed open, and the class goes once it has run', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
        render(fold());
        expect(body()).not.toHaveClass('collapsible-opening');

        await user.click(screen.getByRole('button', { name: /Ставки/ }));
        expect(body()).toHaveClass('collapsible-opening');
        expect(screen.getByText('Вміст')).toBeInTheDocument();
        act(() => {
            vi.advanceTimersByTime(200);
        });
        expect(body()).not.toHaveClass('collapsible-opening');
        expect(rule('.collapsible-opening')).toContain('collapsible-open var(--dur-2)');
        expect(css).toMatch(
            /@keyframes collapsible-open\s*\{\s*from\s*\{\s*grid-template-rows: 0fr;/,
        );
    });

    it('a section remembered open stands open on the first paint', () => {
        window.localStorage.setItem('fold_motion', 'true');
        render(fold());
        expect(screen.getByText('Вміст')).toBeInTheDocument();
        expect(body()).not.toHaveClass('collapsible-opening');
    });

    it('under reduced motion the first frame after the press is the settled one', async () => {
        reduceMotion();
        render(fold());
        await userEvent.click(screen.getByRole('button', { name: /Ставки/ }));
        expect(screen.getByText('Вміст')).toBeInTheDocument();
        expect(body()).not.toHaveClass('collapsible-opening');
    });
});

describe('the press', () => {
    it('presses every touch target under a finger only, 120 ms to 0.98, never under reduced motion', () => {
        const press =
            /@media \(pointer: coarse\) and \(prefers-reduced-motion: no-preference\)\s*\{([\s\S]*?)\n\}/.exec(
                css,
            )?.[1];
        expect(press).toBeDefined();
        expect(press).toContain(':active');
        expect(press).toContain('scale: 0.98;');
        expect(press).toContain('transition: scale var(--dur-1) var(--ease-swift);');
        for (const target of ['button', 'a[href]', "[role='tab']", "[role='button']"]) {
            expect(press).toContain(target);
        }
    });

    it('under a mouse a button changes colour and nothing else', () => {
        render(<Button>Зберегти зміну</Button>);
        expect(screen.getByRole('button').className).not.toMatch(/active:scale|translate-y/);
    });
});

describe('StatCard — a figure that changed rolls, it never counts up', () => {
    it('a figure that arrives after «…» stands at its value at once', () => {
        const { rerender, container } = render(<StatCard label="Придатних" value="…" />);
        rerender(<StatCard label="Придатних" value={128} />);
        expect(container.querySelector(ROLLING)).toBeNull();
        expect(screen.getByText('128')).toBeInTheDocument();
    });

    it('a change on screen rolls its digits', () => {
        const { rerender, container } = render(<StatCard label="Браку" value={3} />);
        rerender(<StatCard label="Браку" value={4} />);
        expect(container.querySelector(ROLLING)).not.toBeNull();
    });
});
