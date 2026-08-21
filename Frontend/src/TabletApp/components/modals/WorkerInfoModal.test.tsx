import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { ConfirmProvider } from '@/components/ui';
import type { WorkerInfo } from '@/types';
import WorkerInfoModal from './WorkerInfoModal';

const worker: WorkerInfo = {
    id: 5,
    unique_code: '101',
    full_name: 'Пішов Петро',
    system_role: 'worker',
    specialization: 'solderer',
};

function renderCard(onRemove = vi.fn()) {
    render(
        <ConfirmProvider>
            <WorkerInfoModal worker={worker} onClose={vi.fn()} onRemove={onRemove} />
        </ConfirmProvider>,
    );
    return onRemove;
}

/**
 * The owner, 20.08.2026: «через панель бригадира — тоже должна быть опция».
 *
 * This card is the foreman's door, and the choice has to be here rather than
 * in the control panel — a person stops coming in while the shop is running,
 * and the tablet in the shop is what is open at that moment.
 */
describe('WorkerInfoModal removing somebody', () => {
    it('offers both ways out, not one', async () => {
        renderCard();

        expect(await screen.findByRole('button', { name: /В архів/ })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Видалити працівника/ })).toBeInTheDocument();
    });

    it('archives, promising the payroll number stays theirs', async () => {
        const onRemove = renderCard();

        await userEvent.click(screen.getByRole('button', { name: /В архів/ }));
        // The number itself, because that is the whole difference between the
        // two buttons and the foreman has to see which one they pressed.
        expect(await screen.findByText(/101 лишається закріпленим/)).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Перевести в архів' }));

        expect(onRemove).toHaveBeenCalledWith(5, 'archive');
    });

    it('deletes, warning the number goes to the next new hire', async () => {
        const onRemove = renderCard();

        await userEvent.click(screen.getByRole('button', { name: /Видалити працівника/ }));
        expect(await screen.findByText(/101 звільниться/)).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Видалити назавжди' }));

        expect(onRemove).toHaveBeenCalledWith(5, 'delete');
    });

    it('does nothing at all when the confirmation is dismissed', async () => {
        const onRemove = renderCard();

        await userEvent.click(screen.getByRole('button', { name: /В архів/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(onRemove).not.toHaveBeenCalled();
    });
});
