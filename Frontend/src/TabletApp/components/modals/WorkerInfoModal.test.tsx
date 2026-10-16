import { render, screen, within } from '@testing-library/react';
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

function renderCard(onArchive = vi.fn(), subject: WorkerInfo = worker) {
    render(
        <ConfirmProvider>
            <WorkerInfoModal worker={subject} onClose={vi.fn()} onArchive={onArchive} />
        </ConfirmProvider>,
    );
    return onArchive;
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
 * This card is the foreman's door — a person stops coming in while the shop is
 * running, and the tablet in the shop is what is open at that moment. Since
 * «Ш-3» (16.10.2026: «ничего не удаляется») the door archives, with a reason;
 * «Видалити працівника» is gone.
 */
describe('WorkerInfoModal taking somebody off the crew', () => {
    it('offers the archive and no hard delete', async () => {
        renderCard();

        expect(await screen.findByRole('button', { name: /Архівувати/ })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Видалити/ })).not.toBeInTheDocument();
    });

    it('archives a leaver, promising the payroll number stays with the card', async () => {
        const onArchive = renderCard();

        await userEvent.click(screen.getByRole('button', { name: /Архівувати/ }));
        expect(await screen.findByText(/101 лишається закріпленим/)).toBeInTheDocument();
        const dialog = screen.getByRole('dialog', { name: 'Архівувати Пішов Петро?' });
        await userEvent.click(within(dialog).getByRole('button', { name: 'Архівувати' }));

        expect(onArchive).toHaveBeenCalledWith(5, 'dismissed');
    });

    it('archives a duplicate registration under its own reason', async () => {
        const onArchive = renderCard();

        await userEvent.click(screen.getByRole('button', { name: /Архівувати/ }));
        await userEvent.click(await screen.findByRole('radio', { name: /Дубль реєстрації/ }));
        const dialog = screen.getByRole('dialog', { name: 'Архівувати Пішов Петро?' });
        await userEvent.click(within(dialog).getByRole('button', { name: 'Архівувати' }));

        expect(onArchive).toHaveBeenCalledWith(5, 'duplicate');
    });

    it('does nothing at all when the dialog is dismissed', async () => {
        const onArchive = renderCard();

        await userEvent.click(screen.getByRole('button', { name: /Архівувати/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(onArchive).not.toHaveBeenCalled();
    });
});
