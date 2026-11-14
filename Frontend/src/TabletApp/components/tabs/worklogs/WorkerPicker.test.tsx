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

describe('WorkerPicker trade tags', () => {
    /**
     * The tag used to be a substring test on the raw post, so it answered two
     * different questions by accident: «Паяння» matched a senior solderer
     * because one key contains the other, and matched no trainee at all
     * because that post is stored in Ukrainian. «Інші» meant `handyman` alone,
     * which left a preparator, a packer and every post a director invented
     * with no tag that would show them.
     */
    const trades: WorkerInfo[] = [
        {
            id: 1,
            unique_code: '1',
            full_name: 'Аваков Іван',
            system_role: 'worker',
            specialization: 'solderer',
        },
        {
            id: 2,
            unique_code: '2',
            full_name: 'Бондар Петро',
            system_role: 'worker',
            specialization: 'senior_welder',
        },
        {
            id: 3,
            unique_code: '3',
            full_name: 'Вовк Марія',
            system_role: 'worker',
            specialization: 'Стажер зварник',
        },
        {
            id: 4,
            unique_code: '4',
            full_name: 'Гнатюк Олег',
            system_role: 'worker',
            specialization: 'packer',
        },
        {
            id: 5,
            unique_code: '5',
            full_name: 'Дідух Ольга',
            system_role: 'worker',
            specialization: 'Начальник дільниці',
        },
    ];

    const renderTrades = () =>
        render(<WorkerPicker workers={trades} selectedId="" onSelect={vi.fn()} />);

    it('«Зварювання» holds every welding post and nothing else', async () => {
        renderTrades();

        await userEvent.click(screen.getByRole('button', { name: 'Зварювання' }));

        expect(screen.getByText('Бондар Петро')).toBeInTheDocument();
        expect(screen.getByText('Вовк Марія')).toBeInTheDocument();
        expect(screen.queryByText('Аваков Іван')).not.toBeInTheDocument();
    });

    it('a senior welder is not a solderer because one key contains the other', async () => {
        renderTrades();

        await userEvent.click(screen.getByRole('button', { name: 'Паяння' }));

        expect(screen.getByText('Аваков Іван')).toBeInTheDocument();
        expect(screen.queryByText('Бондар Петро')).not.toBeInTheDocument();
    });

    it('«Інші» means everybody the trades do not claim, invented posts included', async () => {
        renderTrades();

        await userEvent.click(screen.getByRole('button', { name: 'Інші' }));

        expect(screen.getByText('Гнатюк Олег')).toBeInTheDocument();
        expect(screen.getByText('Дідух Ольга')).toBeInTheDocument();
        expect(screen.queryByText('Аваков Іван')).not.toBeInTheDocument();
        expect(screen.queryByText('Вовк Марія')).not.toBeInTheDocument();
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

describe('WorkerPicker with nobody to pick', () => {
    /**
     * A panel opened before anybody has been registered showed the words
     * «Нікого не знайдено» over a button offering to clear a search that was
     * never typed. The two emptinesses need different words because they need
     * different next steps (C-15).
     */
    it('names the missing roster instead of blaming the search', () => {
        render(<WorkerPicker workers={[]} selectedId="" onSelect={vi.fn()} />);

        expect(screen.getByText('Бригади ще немає')).toBeInTheDocument();
        expect(screen.getByText(/вкладці «Штат»/)).toBeInTheDocument();
    });

    it('offers no reset when there is nothing a reset would bring back', () => {
        render(<WorkerPicker workers={[]} selectedId="" onSelect={vi.fn()} />);

        expect(screen.queryByRole('button', { name: 'Скинути пошук' })).not.toBeInTheDocument();
    });
});

/**
 * «Л-3»: two cards across a phone made every surname «Кравченк…», on the grid
 * that decides whose month the next row counts into. One column below `sm`,
 * the payroll number in front of the name, and the name wraps instead of
 * losing its end.
 */
describe('WorkerPicker card tells two namesakes apart', () => {
    const cardOf = (name: string) =>
        screen.getByRole('button', { name: new RegExp(name) }).closest('button')!;

    it('leads with the payroll number the label is printed with', () => {
        renderPicker();

        expect(screen.getByRole('button', { name: /^№ W-101 ?Шевченко Іван/ })).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: /^№ W-202 ?Шевченко Петро/ }),
        ).toBeInTheDocument();
    });

    // 1024 × 768 beside the sidebar left ≈ 40 px for the name and the
    // browser broke it letter by letter, «e2e_З / варни / к» (night smoke,
    // FAIL 4). A name wraps between words, at most two lines, and a longer
    // one ends in «…» with the whole name on hover — never inside a word.
    it('wraps a long surname between words, never inside one', () => {
        renderPicker();

        const name = screen.getByText('Шевченко Іван');
        expect(name.className).toContain('break-normal');
        expect(name.className).toContain('line-clamp-2');
        expect(name.className).not.toMatch(/break-(words|all)/);
        expect(name.className).not.toContain('truncate');
        expect(name).toHaveAttribute('title', 'Шевченко Іван');
    });

    it('gives a phone one card per row, and a card a floor wide enough for a surname', () => {
        renderPicker();

        const grid = cardOf('Коваль Марія').parentElement!;
        expect(grid.className).toContain('grid-cols-1');
        // At most four per row (today's look at 1440), never under 15rem:
        // fewer cards per row on the 1024 tablet rather than narrower ones.
        expect(grid.className).toContain(
            'sm:grid-cols-[repeat(auto-fill,minmax(max(15rem,calc(25%_-_0.5rem)),1fr))]',
        );
    });
});
