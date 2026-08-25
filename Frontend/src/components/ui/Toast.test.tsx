import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { ToastProvider, useToast } from './index';
import { expectNoA11yViolations } from '@/test/a11y';

/**
 * The undo half of the toast.
 *
 * A confirm dialog on a reversible action is worse than nothing: a foreman
 * deleting output entries taps «Так» dozens of times a shift and has stopped
 * reading the question by the fourth, so the dialog costs a tap every time and
 * protects on none of them. Undo asks nothing and is there for the one time in
 * fifty it is needed — which only works if the button is actually reachable
 * and the message stays up long enough to notice.
 */

function Harness({ onUndo }: { onUndo?: () => void }) {
    const toast = useToast();
    return (
        <button
            type="button"
            onClick={() =>
                onUndo ? toast.undo('Запис видалено', onUndo) : toast.success('Запис збережено')
            }
        >
            Зробити
        </button>
    );
}

const show = (onUndo?: () => void) =>
    render(
        <ToastProvider>
            <Harness {...(onUndo ? { onUndo } : {})} />
        </ToastProvider>,
    );

describe('Toast undo', () => {
    it('offers the way back beside what was done', async () => {
        const user = userEvent.setup();
        show(vi.fn());

        await user.click(screen.getByRole('button', { name: 'Зробити' }));

        expect(screen.getByText('Запис видалено')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Скасувати' })).toBeInTheDocument();
    });

    it('runs the undo and then gets out of the way', async () => {
        const undo = vi.fn();
        const user = userEvent.setup();
        show(undo);

        await user.click(screen.getByRole('button', { name: 'Зробити' }));
        await user.click(screen.getByRole('button', { name: 'Скасувати' }));

        expect(undo).toHaveBeenCalledTimes(1);
        // Leaving it up would invite a second press, and a second undo would
        // re-add the row twice.
        expect(screen.queryByRole('button', { name: 'Скасувати' })).not.toBeInTheDocument();
    });

    it('puts no button on an ordinary notification', async () => {
        const user = userEvent.setup();
        show();

        await user.click(screen.getByRole('button', { name: 'Зробити' }));

        expect(screen.getByText('Запис збережено')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Скасувати' })).not.toBeInTheDocument();
    });

    it('stays up long enough to be noticed and reached', async () => {
        // Seven seconds, not the usual three: the person has to register that
        // the wrong row went and then reach a button on a tablet held in one
        // hand. Asserted through the timer rather than by waiting for it.
        vi.useFakeTimers({ shouldAdvanceTime: true });
        try {
            const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
            show(vi.fn());

            await user.click(screen.getByRole('button', { name: 'Зробити' }));
            // Through act(), because the toast hides itself from a timer
            // callback and React would otherwise not have re-rendered by the
            // time the assertion looks.
            act(() => {
                vi.advanceTimersByTime(6000);
            });
            expect(screen.getByRole('button', { name: 'Скасувати' })).toBeInTheDocument();

            act(() => {
                vi.advanceTimersByTime(1500);
            });
            expect(screen.queryByRole('button', { name: 'Скасувати' })).not.toBeInTheDocument();
        } finally {
            vi.useRealTimers();
        }
    });

    it('has no accessibility violations', async () => {
        const user = userEvent.setup();
        const { container } = show(vi.fn());

        await user.click(screen.getByRole('button', { name: 'Зробити' }));

        await expectNoA11yViolations(container);
    });
});
