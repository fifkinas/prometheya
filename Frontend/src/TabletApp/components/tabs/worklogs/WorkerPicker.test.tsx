import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import type { WorkerInfo } from '@/types';
import WorkerPicker, { type WorkerDayTotals } from './WorkerPicker';

/**
 * The picker as it behaves at plant scale.
 *
 * It used to be a bare grid of buttons with no search: at 24 people that was
 * merely tedious, and the owner asked for search because the plant is heading
 * for 100+ (18.08.2026). These tests pin the three things that answer that:
 * finding a person, seeing whom you already recorded, and getting out of an
 * empty result.
 */
const workers: WorkerInfo[] = [
    {
        id: 1,
        unique_code: 'W-101',
        full_name: 'Шевченко Іван',
        system_role: 'worker',
        specialization: 'solderer',
    },
    {
        id: 2,
        unique_code: 'W-202',
        full_name: 'Шевченко Петро',
        system_role: 'worker',
        specialization: 'welder',
    },
    {
        id: 3,
        unique_code: 'W-303',
        full_name: 'Коваль Марія',
        system_role: 'worker',
        specialization: 'assembler',
    },
];

function renderPicker(totals?: Map<number, WorkerDayTotals>) {
    const onSelect = vi.fn();
    render(
        <WorkerPicker
            workers={workers}
            selectedId=""
            onSelect={onSelect}
            {...(totals ? { totals } : {})}
        />,
    );
    return { onSelect };
}

describe('WorkerPicker search', () => {
    it('narrows the grid by surname', async () => {
        renderPicker();

        await userEvent.type(
            screen.getByLabelText('Пошук працівника за прізвищем або табельним номером'),
            'коваль',
        );

        expect(screen.getByText('Коваль Марія')).toBeInTheDocument();
        expect(screen.queryByText('Шевченко Іван')).not.toBeInTheDocument();
    });

    it('finds a person by payroll number — half the shop shares a surname', async () => {
        renderPicker();

        await userEvent.type(
            screen.getByLabelText('Пошук працівника за прізвищем або табельним номером'),
            '202',
        );

        expect(screen.getByText('Шевченко Петро')).toBeInTheDocument();
        expect(screen.queryByText('Шевченко Іван')).not.toBeInTheDocument();
    });

    it('offers a way back when nothing matches', async () => {
        renderPicker();
        const box = screen.getByLabelText('Пошук працівника за прізвищем або табельним номером');

        await userEvent.type(box, 'Мельник');
        expect(screen.getByText('Нікого не знайдено')).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Скинути пошук' }));
        expect(screen.getByText('Шевченко Іван')).toBeInTheDocument();
    });
});

describe('WorkerPicker day totals', () => {
    it("shows today's output and scrap on the card", () => {
        renderPicker(new Map([[1, { good: 40, defect: 3 }]]));

        expect(screen.getByText('40 шт')).toBeInTheDocument();
        expect(screen.getByText('−3 брак')).toBeInTheDocument();
    });

    it('«З виробітком» keeps only the people already recorded', async () => {
        renderPicker(
            new Map([
                [1, { good: 40, defect: 0 }],
                // Recorded, and all of it scrap: still someone the foreman has
                // already entered, so the chip must not hide them.
                [2, { good: 0, defect: 5 }],
                [3, { good: 0, defect: 0 }],
            ]),
        );

        await userEvent.click(screen.getByRole('button', { name: 'З виробітком' }));

        expect(screen.getByText('Шевченко Іван')).toBeInTheDocument();
        expect(screen.getByText('Шевченко Петро')).toBeInTheDocument();
        expect(screen.queryByText('Коваль Марія')).not.toBeInTheDocument();
    });
});
