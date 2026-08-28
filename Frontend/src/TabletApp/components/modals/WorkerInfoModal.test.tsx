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

function renderCard(onRemove = vi.fn(), subject: WorkerInfo = worker) {
    render(
        <ConfirmProvider>
            <WorkerInfoModal worker={subject} onClose={vi.fn()} onRemove={onRemove} />
        </ConfirmProvider>,
    );
    return onRemove;
}

/**
 * What the card is for, before it is a way to remove anybody: a foreman taps a
 * row and checks he has the right person. The owner, 28.08.2026, asked for the
 * face to be the card rather than a marker at the top of it.
 */
describe('WorkerInfoModal as a card', () => {
    it('names the person in the header the × sits in', async () => {
        renderCard();

        // The heading used to be in the body and the header held nothing but
        // the close button — a bordered empty strip across the top.
        expect(await screen.findByRole('heading', { name: 'Пішов Петро' })).toBeInTheDocument();
    });

    it('says the post and the payroll number without a line of its own for each', () => {
        renderCard();

        expect(screen.getByText(/Паяльник · № 101/)).toBeInTheDocument();
    });

    it('shows the face big enough to recognise, and bigger on a tap', () => {
        renderCard(vi.fn(), { ...worker, photo_version: 4 });

        const face = screen.getByRole('button', { name: 'Фото: Пішов Петро' });
        expect(face.querySelector('img')).toHaveAttribute(
            'src',
            '/api/v1/workers/5/photo?size=full&v=4',
        );
        expect(face.querySelector('img')!.className).toContain('h-24');
    });

    it('leaves closing to the × rather than spending a button on it', () => {
        renderCard();

        // Three full-width buttons where two of them removed somebody and the
        // third did nothing. Escape, the backdrop and the × all still close it,
        // and the × is what is left — it carries the label, not the text.
        expect(screen.queryByText('Закрити')).toBeNull();
        expect(screen.getByRole('button', { name: 'Закрити' })).toBeInTheDocument();
    });
});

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
