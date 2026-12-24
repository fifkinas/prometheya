import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { useState } from 'react';
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { KIOSK_CLASS } from '@/features/stations/kioskViewport';
import { useMotionAllowed } from '@/hooks/useMotionAllowed';
import { applyTheme } from '@/theme/useTheme';

import { ChipSwap } from './ChipSwap';
import { Modal } from './Modal';
import { RollingFigure } from './RollingFigure';
import { ToastProvider, useToast } from './Toast';

/**
 * «Р-27i» m8: a station's screen (`html.kiosk`) keeps the press, the scan
 * flash, the batch fill and the figure's tick — no layer motion (pass i-2's
 * dialog, notification and theme), no roll, no row entry, no chip fade. A
 * layer there opens and closes in the same frame, as under reduced motion.
 */

const root = document.documentElement;
beforeEach(() => root.classList.add(KIOSK_CLASS));
afterEach(() => {
    root.classList.remove(KIOSK_CLASS, 'theme-transition');
    vi.useRealTimers();
});

const MOTION =
    /\b(backdrop-in|backdrop-out|dialog-in|dialog-out|animate-drawer-in|drawer-out|toast-in|toast-out|chip-in|chip-out)\b/;

describe('motion on a station', () => {
    it('is not allowed while the page is a kiosk, and is again once the class leaves', async () => {
        const { result } = renderHook(() => useMotionAllowed());
        expect(result.current).toBe(false);
        // The observer reports on a microtask.
        await act(async () => {
            root.classList.remove(KIOSK_CLASS);
            await Promise.resolve();
        });
        expect(result.current).toBe(true);
    });

    it('a dialog opens in its settled frame and leaves in the same frame', async () => {
        const user = userEvent.setup();
        function Harness() {
            const [open, setOpen] = useState(false);
            return (
                <>
                    <button onClick={() => setOpen(true)}>Відкрити</button>
                    <Modal isOpen={open} onClose={() => setOpen(false)} title="Брак">
                        <input aria-label="Причина" />
                    </Modal>
                </>
            );
        }
        render(<Harness />);
        await user.click(screen.getByText('Відкрити'));
        const dialog = screen.getByRole('dialog');
        expect(dialog.className).not.toMatch(MOTION);
        expect(dialog.parentElement?.className ?? '').not.toMatch(MOTION);

        await user.keyboard('{Escape}');
        expect(document.querySelector('[data-closing]')).toBeNull();
        expect(screen.queryByText('Брак')).not.toBeInTheDocument();
    });

    it('a dialog that asks for it enters and leaves with motion there too («Р-27z-5»)', async () => {
        const user = userEvent.setup();
        function Harness() {
            const [open, setOpen] = useState(false);
            return (
                <>
                    <button onClick={() => setOpen(true)}>Відкрити</button>
                    <Modal
                        isOpen={open}
                        onClose={() => setOpen(false)}
                        title="Вхід за стіл"
                        stationMotion
                    >
                        <input aria-label="Пароль" />
                    </Modal>
                </>
            );
        }
        const { unmount } = render(<Harness />);
        await user.click(screen.getByText('Відкрити'));
        const dialog = screen.getByRole('dialog');
        expect(dialog).toHaveClass('dialog-in');
        // The mark the stylesheet's net lets through, on both layers.
        expect(dialog).toHaveAttribute('data-station-motion');
        expect(dialog.parentElement).toHaveClass('backdrop-in');
        expect(dialog.parentElement).toHaveAttribute('data-station-motion');
        await user.keyboard('{Escape}');
        expect(document.querySelector('[data-closing]')).not.toBeNull();
        unmount();

        const matchMedia = window.matchMedia;
        window.matchMedia = ((query: string) => ({
            matches: query.includes('prefers-reduced-motion'),
            media: query,
            addEventListener: () => undefined,
            removeEventListener: () => undefined,
        })) as unknown as typeof window.matchMedia;
        try {
            render(<Harness />);
            await user.click(screen.getByText('Відкрити'));
            expect(screen.getByRole('dialog').className).not.toMatch(MOTION);
        } finally {
            window.matchMedia = matchMedia;
        }
    });

    it('a notification neither enters nor leaves', () => {
        function Harness() {
            const toast = useToast();
            return (
                <button type="button" onClick={() => toast.show('Скан записано', 'info', 0)}>
                    Показати
                </button>
            );
        }
        render(
            <ToastProvider>
                <Harness />
            </ToastProvider>,
        );
        fireEvent.click(screen.getByRole('button', { name: 'Показати' }));
        expect(screen.getByRole('status').className).not.toMatch(MOTION);
        fireEvent.click(screen.getByRole('button', { name: 'Приховати сповіщення' }));
        expect(screen.queryByText('Скан записано')).not.toBeInTheDocument();
    });

    it('the theme does not cross-fade', () => {
        applyTheme('light', true);
        expect(root).not.toHaveClass('theme-transition');
    });

    it('a figure does not roll and a chip does not fade', () => {
        const { container, rerender } = render(
            <>
                <RollingFigure value={12} />
                <ChipSwap swapKey="a">
                    <span>Відкрито</span>
                </ChipSwap>
            </>,
        );
        rerender(
            <>
                <RollingFigure value={13} />
                <ChipSwap swapKey="b">
                    <span>Здано</span>
                </ChipSwap>
            </>,
        );
        expect(container.querySelector('.figure-roll-cell')).toBeNull();
        expect(container.innerHTML).not.toMatch(MOTION);
        expect(screen.queryByText('Відкрито')).not.toBeInTheDocument();
    });

    it('the stylesheet stops every shared entry under html.kiosk, and keeps the press', () => {
        const css = readFileSync(resolve(process.cwd(), 'src/index.css'), 'utf-8');
        // «Р-27z-5»: the net lets through the panels that carry the mark, only them.
        const net =
            /html\.kiosk\s*:is\(([^)]*)\):not\(\[data-station-motion\]\)\s*\{\s*animation: none;/.exec(
                css,
            )?.[1] ?? '';
        for (const entry of [
            '.animate-fade-in',
            '.animate-rise',
            '.stagger-item',
            '.dialog-in',
            '.toast-in',
            '.menu-in',
            '.panel-enter-right',
            '.row-enter',
            '.chip-in',
            '.collapsible-opening',
            '.roll-in-up',
        ]) {
            expect(net).toContain(entry);
        }
        // The station's own three stay: the scan flash, the batch fill, the press.
        expect(net).not.toContain('batch-fill');
        expect(css).toMatch(
            /html\.kiosk :is\(\.mark-travel, \.meter-fill, \.is-stale\)\s*\{\s*transition: none;/,
        );
        expect(css).not.toMatch(/html\.kiosk[^{]*:active/);
    });
});
