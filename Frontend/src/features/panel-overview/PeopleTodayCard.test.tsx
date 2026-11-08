import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import PeopleTodayCard from './PeopleTodayCard';
import * as fx from './overviewFixtures';
import { peopleToday } from './overviewMath';

const DAY = '2026-11-06';
const viewer = () => fx.staff().find((w) => w.id === fx.VIEWER_ID)?.unique_code ?? null;

describe('PeopleTodayCard', () => {
    it('draws the day in counts and the four reasons, and opens the timesheet', async () => {
        const onTimesheet = vi.fn();
        const people = peopleToday(fx.staff(), fx.liveAttendance(DAY), DAY, viewer());
        const { container } = render(
            <PeopleTodayCard people={people} seated={14} onTimesheet={onTimesheet} />,
        );
        expect(screen.getByText('на зміні з 25')).toBeInTheDocument();
        expect(screen.getByText('за столами')).toBeInTheDocument();
        expect(screen.getByText('без відмітки')).toBeInTheDocument();
        for (const chip of ['Лікарняний 2', 'Відпустка 1', 'Відгул 0', 'Прогул 1']) {
            expect(container).toHaveTextContent(chip);
        }
        // A count, not a list: no names on this card.
        expect(container).not.toHaveTextContent('Савчук');
        await userEvent.click(screen.getByRole('button', { name: 'Табель' }));
        expect(onTimesheet).toHaveBeenCalledOnce();
    });

    it('leaves «за столами» out when the hall is not read', () => {
        const people = peopleToday(fx.staff(), fx.liveAttendance(DAY), DAY, viewer());
        render(<PeopleTodayCard people={people} seated={null} onTimesheet={vi.fn()} />);
        expect(screen.queryByText('за столами')).not.toBeInTheDocument();
    });

    it('says nobody is marked yet instead of a row of zeros', () => {
        const people = peopleToday(fx.staff(), [], DAY, viewer());
        const { container } = render(
            <PeopleTodayCard people={people} seated={0} onTimesheet={vi.fn()} />,
        );
        expect(container).toHaveTextContent('Ще нікого не відмічено: 25 з 25 без відмітки.');
        expect(container).not.toHaveTextContent('Лікарняний');
    });

    it('says the timesheet is empty when nobody is on it', () => {
        const people = peopleToday([], [], DAY, null);
        render(<PeopleTodayCard people={people} seated={null} onTimesheet={vi.fn()} />);
        expect(screen.getByText('У табелі на сьогодні нікого немає.')).toBeInTheDocument();
    });
});
