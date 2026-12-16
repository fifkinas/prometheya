import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { useState } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { applyTheme } from '@/theme/useTheme';

import { openDialogCount } from './dialogStack';
import { LAYER_EXIT_MS } from './layerMotion';
import { Modal } from './Modal';
import { ToastProvider, useToast } from './Toast';

/**
 * «Р-27i» pass i-2: a layer comes from its edge or its button and leaves
 * faster than it came (sentence 3 of «Рух», docs/frontend.md). What is held
 * here: the closing state is closed for everything but the eye (focus, the
 * stack, the page), the exit lasts exactly what the stylesheet says, a closing
 * dialog shows what it showed, a re-render replays no entry, and under reduced
 * motion the first frame is the settled one — no motion class, no closing
 * state.
 */

let originalMatchMedia: typeof window.matchMedia;
beforeEach(() => {
    originalMatchMedia = window.matchMedia;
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

/** The classes of this pass that move something; none may stand under reduced motion. */
const MOTION = [
    'backdrop-in',
    'backdrop-out',
    'backdrop-out-drawer',
    'dialog-in',
    'dialog-out',
    'animate-drawer-in',
    'drawer-out',
    'toast-in',
    'toast-out',
    'animate-fade-in-up',
];
const hasMotion = (el: Element) => MOTION.some((name) => el.classList.contains(name));

function Harness({ placement }: { placement?: 'center' | 'side' }) {
    const [open, setOpen] = useState(false);
    return (
        <>
            <button onClick={() => setOpen(true)}>Відкрити</button>
            <Modal
                isOpen={open}
                onClose={() => setOpen(false)}
                title="Розрахунок ЗП"
                {...(placement ? { placement } : {})}
            >
                <input aria-label="Від" />
                <input aria-label="До" />
            </Modal>
        </>
    );
}

describe('the exit durations', () => {
    it('match the stylesheet, so the unmount neither cuts the exit nor holds a finished one', () => {
        const css = readFileSync(resolve(process.cwd(), 'src/index.css'), 'utf-8');
        const token = (name: string) =>
            Number(new RegExp(`--${name}:\\s*(\\d+)ms`).exec(css)?.[1] ?? NaN);
        const rule = (cls: string) => new RegExp(`\\.${cls}\\s*\\{([^}]*)\\}`).exec(css)?.[1];

        expect(token('dur-leave')).toBe(LAYER_EXIT_MS.dialog);
        expect(token('dur-2')).toBe(LAYER_EXIT_MS.drawer);
        expect(token('dur-leave-toast')).toBe(LAYER_EXIT_MS.toast);
        expect(rule('dialog-out')).toContain('var(--dur-leave)');
        expect(rule('backdrop-out')).toContain('var(--dur-leave)');
        expect(rule('drawer-out')).toContain('var(--dur-2)');
        expect(rule('backdrop-out-drawer')).toContain('var(--dur-2)');
        expect(rule('toast-out')).toContain('var(--dur-leave-toast)');
        // An exit leaves faster than its entry came, on the exit curve.
        expect(LAYER_EXIT_MS.dialog).toBeLessThan(token('dur-2'));
        expect(LAYER_EXIT_MS.drawer).toBeLessThan(token('dur-3'));
        expect(LAYER_EXIT_MS.toast).toBeLessThan(token('dur-2'));
        for (const cls of ['dialog-out', 'drawer-out', 'toast-out', 'backdrop-out']) {
            expect(rule(cls)).toContain('var(--ease-exit)');
        }
        // An entry is `backwards`: nothing stays transformed once it landed.
        for (const cls of ['dialog-in', 'animate-drawer-in', 'menu-in', 'toast-in']) {
            expect(rule(cls)).toContain('backwards');
        }
    });
});

describe('Modal — the closing state', () => {
    function appRoot() {
        const root = document.createElement('div');
        root.id = 'root';
        document.body.appendChild(root);
        return root;
    }
    afterEach(() => document.getElementById('root')?.remove());

    it('a closing modal does not trap focus: closing is closed for the stack, the page and the keyboard', async () => {
        const user = userEvent.setup();
        const root = appRoot();
        render(<Harness />);
        const opener = screen.getByText('Відкрити');

        await user.click(opener);
        expect(openDialogCount()).toBe(1);
        await user.keyboard('{Escape}');

        // Still drawn for its exit …
        const leaving = document.querySelector('[data-closing]');
        expect(leaving).not.toBeNull();
        expect(leaving?.querySelector('[role="dialog"]')).toHaveClass('dialog-out');
        expect(leaving).toHaveClass('backdrop-out');
        // … but closed for everything else, at once.
        expect(leaving).toHaveAttribute('inert');
        expect(leaving).toHaveAttribute('aria-hidden', 'true');
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        expect(openDialogCount()).toBe(0);
        expect(root.hasAttribute('inert')).toBe(false);
        expect(document.documentElement).not.toHaveClass('dialog-open');
        expect(document.body.getAttribute('style') ?? '').toBe('');
        expect(document.activeElement).toBe(opener);

        // Tab and Escape belong to the page again: the trap's listener is gone,
        // so nothing is held back or pulled into the leaving dialog. (`inert`
        // takes it out of the tab order in a browser; jsdom does not implement
        // that, so the attribute above is the proof of it.)
        const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
        opener.dispatchEvent(tab);
        expect(tab.defaultPrevented).toBe(false);
        expect(document.activeElement).toBe(opener);

        await act(async () => {
            await new Promise((done) => setTimeout(done, LAYER_EXIT_MS.dialog + 20));
        });
        expect(document.querySelector('[data-closing]')).toBeNull();
    });

    it('the drawer leaves by its edge in 200 ms, then tells its parent it has left', () => {
        vi.useFakeTimers();
        const onExited = vi.fn();
        const { rerender } = render(
            <Modal
                isOpen
                onClose={() => {}}
                placement="side"
                ariaLabel="Картка людини"
                onExited={onExited}
            >
                <p>Картка</p>
            </Modal>,
        );
        expect(screen.getByRole('dialog')).toHaveClass('animate-drawer-in');

        rerender(
            <Modal
                isOpen={false}
                onClose={() => {}}
                placement="side"
                ariaLabel="Картка людини"
                onExited={onExited}
            >
                <p>Картка</p>
            </Modal>,
        );
        const leaving = document.querySelector('[data-closing]');
        expect(leaving).toHaveClass('backdrop-out-drawer');
        expect(leaving?.querySelector('[role="dialog"]')).toHaveClass('drawer-out');

        act(() => {
            vi.advanceTimersByTime(LAYER_EXIT_MS.drawer - 10);
        });
        expect(document.querySelector('[data-closing]')).not.toBeNull();
        expect(onExited).not.toHaveBeenCalled();
        act(() => {
            vi.advanceTimersByTime(20);
        });
        expect(document.querySelector('[data-closing]')).toBeNull();
        expect(onExited).toHaveBeenCalledTimes(1);
    });

    it('a closing dialog keeps showing what it showed, though the caller cleared it', () => {
        const draw = (rack: { name: string } | null) => (
            <Modal isOpen={rack !== null} onClose={() => {}} title="Стелаж">
                <p>{rack ? rack.name : 'порожньо'}</p>
            </Modal>
        );
        const { rerender } = render(draw({ name: 'Стелаж А-3' }));
        rerender(draw(null));

        expect(document.querySelector('[data-closing]')).toHaveTextContent('Стелаж А-3');
        expect(screen.queryByText('порожньо')).not.toBeInTheDocument();
    });

    it('opening it again while it leaves brings it back, live', async () => {
        const user = userEvent.setup();
        render(<Harness />);
        await user.click(screen.getByText('Відкрити'));
        await user.keyboard('{Escape}');
        await user.click(screen.getByText('Відкрити'));

        const dialog = screen.getByRole('dialog');
        expect(dialog).toHaveClass('dialog-in');
        expect(document.querySelector('[data-closing]')).toBeNull();
        expect(openDialogCount()).toBe(1);
    });

    it('a re-render (a refetch under the dialog) replays no entry', () => {
        const draw = (count: number) => (
            <Modal isOpen onClose={() => {}} title="Замовлення">
                <p>{count} шт.</p>
            </Modal>
        );
        const { rerender } = render(draw(1));
        const panel = screen.getByRole('dialog');
        const before = panel.className;

        rerender(draw(2));

        // The same node with the same class: CSS starts an animation on a new
        // node or a new animation name, and neither happened.
        expect(screen.getByRole('dialog')).toBe(panel);
        expect(panel.className).toBe(before);
        expect(panel).toHaveTextContent('2 шт.');
    });
});

describe('Modal — reduced motion', () => {
    it('the first frame is the settled one, and a close removes it in the same frame', async () => {
        reduceMotion();
        const onExited = vi.fn();
        const user = userEvent.setup();
        function Reduced() {
            const [open, setOpen] = useState(false);
            return (
                <>
                    <button onClick={() => setOpen(true)}>Відкрити</button>
                    <Modal
                        isOpen={open}
                        onClose={() => setOpen(false)}
                        title="Тест"
                        onExited={onExited}
                    >
                        <input aria-label="Поле" />
                    </Modal>
                </>
            );
        }
        render(<Reduced />);
        await user.click(screen.getByText('Відкрити'));

        const dialog = screen.getByRole('dialog');
        expect(hasMotion(dialog)).toBe(false);
        expect(hasMotion(dialog.parentElement!)).toBe(false);
        expect(getComputedStyle(dialog).animationName || 'none').toBe('none');
        expect(dialog.style.transform).toBe('');
        expect(dialog.style.opacity).toBe('');

        await user.keyboard('{Escape}');
        expect(document.querySelector('[data-closing]')).toBeNull();
        expect(screen.queryByText('Тест')).not.toBeInTheDocument();
        expect(onExited).toHaveBeenCalledTimes(1);
    });

    it('the drawer neither enters nor leaves', () => {
        reduceMotion();
        const { rerender } = render(
            <Modal isOpen onClose={() => {}} placement="side" ariaLabel="Картка людини">
                <p>Картка</p>
            </Modal>,
        );
        expect(hasMotion(screen.getByRole('dialog'))).toBe(false);
        rerender(
            <Modal isOpen={false} onClose={() => {}} placement="side" ariaLabel="Картка людини">
                <p>Картка</p>
            </Modal>,
        );
        expect(screen.queryByText('Картка')).not.toBeInTheDocument();
    });
});

function ToastHarness() {
    const toast = useToast();
    return (
        <>
            <button type="button" onClick={() => toast.show('Перша', 'info', 0)}>
                Перша
            </button>
            <button type="button" onClick={() => toast.show('Друга', 'info', 0)}>
                Друга
            </button>
        </>
    );
}

describe('Toast — in, out and the stack', () => {
    it('enters by its class and leaves in 160 ms, hidden at once from the reader and the pointer', () => {
        vi.useFakeTimers();
        render(
            <ToastProvider>
                <ToastHarness />
            </ToastProvider>,
        );
        fireEvent.click(screen.getByRole('button', { name: 'Перша' }));
        const note = screen.getByRole('status');
        expect(note).toHaveClass('toast-in');

        fireEvent.click(screen.getByRole('button', { name: 'Приховати сповіщення' }));
        expect(note).toHaveClass('toast-out');
        expect(note).toHaveAttribute('aria-hidden', 'true');
        expect(note).toHaveAttribute('inert');
        expect(note).toHaveClass('pointer-events-none');
        expect(screen.queryByRole('status')).not.toBeInTheDocument();

        act(() => {
            vi.advanceTimersByTime(LAYER_EXIT_MS.toast - 10);
        });
        expect(screen.getByText('Перша', { selector: 'p' })).toBeInTheDocument();
        act(() => {
            vi.advanceTimersByTime(20);
        });
        expect(screen.queryByText('Перша', { selector: 'p' })).not.toBeInTheDocument();
    });

    it('the stack closes the gap by moving: the one that stays travels from where it stood', () => {
        vi.useFakeTimers();
        // jsdom lays nothing out: stand each notification 100 px under the one before.
        vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
            this: HTMLElement,
        ) {
            const index = this.parentElement
                ? Array.from(this.parentElement.children).indexOf(this)
                : 0;
            return { top: index * 100, left: 0, width: 300, height: 80 } as DOMRect;
        });
        render(
            <ToastProvider>
                <ToastHarness />
            </ToastProvider>,
        );
        fireEvent.click(screen.getByRole('button', { name: 'Перша' }));
        fireEvent.click(screen.getByRole('button', { name: 'Друга' }));
        const second = screen
            .getByText('Друга', { selector: 'p' })
            .closest<HTMLElement>('[role="status"]')!;
        expect(second.style.transition).toBe('');

        const [closeFirst] = screen.getAllByRole('button', { name: 'Приховати сповіщення' });
        fireEvent.click(closeFirst!);
        act(() => {
            vi.advanceTimersByTime(LAYER_EXIT_MS.toast + 10);
        });

        // It moved up 100 px into the gap, and does so by a transition on
        // `transform` rather than in one frame.
        expect(screen.queryByText('Перша', { selector: 'p' })).not.toBeInTheDocument();
        expect(second.style.transition).toContain('transform');
        expect(second.style.transform).toBe('');
    });

    it('under reduced motion it neither enters, nor leaves, nor travels', async () => {
        reduceMotion();
        const user = userEvent.setup();
        render(
            <ToastProvider>
                <ToastHarness />
            </ToastProvider>,
        );
        await user.click(screen.getByRole('button', { name: 'Перша' }));
        await user.click(screen.getByRole('button', { name: 'Друга' }));
        const second = screen
            .getByText('Друга', { selector: 'p' })
            .closest<HTMLElement>('[role="status"]')!;
        expect(hasMotion(second)).toBe(false);

        const [closeFirst] = screen.getAllByRole('button', { name: 'Приховати сповіщення' });
        await user.click(closeFirst!);
        expect(screen.queryByText('Перша', { selector: 'p' })).not.toBeInTheDocument();
        expect(second.style.transition).toBe('');
        expect(second.style.transform).toBe('');
    });
});

describe('the theme cross-fade', () => {
    afterEach(() => document.documentElement.classList.remove('theme-transition'));

    it('cross-fades colours for the switch alone', () => {
        vi.useFakeTimers();
        applyTheme('light', true);
        expect(document.documentElement).toHaveClass('theme-transition');
        vi.advanceTimersByTime(300);
        expect(document.documentElement).not.toHaveClass('theme-transition');
    });

    it('never under reduced motion: the new theme stands in the next frame', () => {
        reduceMotion();
        applyTheme('dark', true);
        expect(document.documentElement).not.toHaveClass('theme-transition');
        expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
    });
});
