import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, onTestFinished } from 'vitest';

import PanelDayControl from './PanelDayControl';
import { PanelDayContext, resolveDay, storeDay, type ChosenDay } from './panelDay';
import { enterDay, lendShowPicker, pickerOf, typedDay } from '@/test/dateField';

const TODAY = '2026-11-17';

/** The panel's state as `PanelApp` holds it, around the control alone. */
function Harness({ start = null }: { start?: string | null }) {
    const [chosen, setChosen] = useState<ChosenDay | null>(start ? storeDay(start, TODAY) : null);
    const day = resolveDay(chosen, TODAY);
    return (
        <PanelDayContext.Provider
            value={{
                day,
                today: TODAY,
                isToday: day === TODAY,
                setDay: (picked) => setChosen(storeDay(picked, TODAY)),
            }}
        >
            <PanelDayControl time="16:25" />
            <p data-testid="shown">{day}</p>
        </PanelDayContext.Provider>
    );
}

const dayButton = () => screen.getByRole('button', { name: /^День панелі:/ });

// «Р-27m» (P-156 D3): the bar's date is a control.
describe('PanelDayControl', () => {
    it('reads as the bar did on today, the day a button and the clock after it', () => {
        render(<Harness />);

        expect(dayButton()).toHaveAccessibleName('День панелі: вівторок, 17 листопада. Змінити');
        expect(screen.getByText('16:25')).toBeInTheDocument();
        expect(screen.queryByText('не сьогодні')).not.toBeInTheDocument();
    });

    it('opens, and steps a day back', async () => {
        const user = userEvent.setup();
        render(<Harness />);

        await user.click(dayButton());
        expect(screen.getByRole('dialog', { name: 'День, за який показано дані' })).toBeVisible();
        await user.click(screen.getByRole('button', { name: 'Попередній день' }));

        expect(screen.getByTestId('shown')).toHaveTextContent('2026-11-16');
        expect(dayButton()).toHaveAccessibleName('День панелі: понеділок, 16 листопада. Змінити');
    });

    it('refuses a day after today', async () => {
        const user = userEvent.setup();
        onTestFinished(lendShowPicker());
        render(<Harness />);

        await user.click(dayButton());
        expect(screen.getByRole('button', { name: 'Наступний день' })).toBeDisabled();
        const field = screen.getByLabelText('День, за який показано дані', {
            selector: 'input',
        });
        expect(pickerOf(field)).toHaveAttribute('max', TODAY);
        enterDay(field, '2026-11-20');

        expect(screen.getByTestId('shown')).toHaveTextContent(TODAY);
        // The refused day does not stay in the field: it draws the shown day back.
        expect(field).toHaveValue(typedDay(TODAY));
    });

    it('says «не сьогодні» on a chosen day, and «Сьогодні» in the bar takes it back', async () => {
        const user = userEvent.setup();
        render(<Harness start="2026-11-16" />);

        expect(screen.getByText('не сьогодні')).toBeInTheDocument();
        expect(screen.queryByText('16:25')).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Сьогодні' }));

        expect(screen.getByTestId('shown')).toHaveTextContent(TODAY);
        expect(screen.queryByText('не сьогодні')).not.toBeInTheDocument();
    });

    it('draws the short form for 768–1023 px beside the long one', () => {
        render(<Harness />);

        expect(screen.getByText('вт, 17.11')).toHaveClass('lg:hidden');
        expect(screen.getByText('вівторок, 17 листопада')).toHaveClass('hidden', 'lg:inline');
    });

    it('keeps the short form to 1279 px on a chosen day, where the bar holds two more things', () => {
        render(<Harness start="2026-11-16" />);

        expect(screen.getByText('пн, 16.11')).toHaveClass('xl:hidden');
        expect(screen.getByText('понеділок, 16 листопада')).toHaveClass('hidden', 'xl:inline');
    });

    it('closes on Escape', async () => {
        const user = userEvent.setup();
        render(<Harness />);

        await user.click(dayButton());
        await user.keyboard('{Escape}');

        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
});
