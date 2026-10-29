import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import BatteryPicker from './BatteryPicker';

/**
 * Step 2 of the output form: the chips, and the emptiness under them.
 *
 * The tags were drawn over a bare grid, so a tag matching no active model and
 * a plant with no active models at all looked exactly alike: an empty strip
 * under four buttons. Neither said that «Додати» was never going to light up,
 * and neither said what to do next (C-15).
 *
 * The four buttons themselves were the second half of that defect. They were
 * literals in the tablet — «EVE», «Samsung» → «50S», «Molicel» → «P42A» —
 * matched against the battery's name, and the plant has never built a card on
 * a P42A cell. A quarter of the filter therefore emptied the grid by
 * construction. The chips are now the makers of the cards the server sent.
 */
const EVE = {
    id: '1',
    name: 'PRO-6S3P-21700-EVE50E-01',
    norm: 40,
    manufacturer: 'EVE',
    cell_code: 'EVE50E',
};
const SAMSUNG = {
    id: '2',
    name: 'PRO-12S2P-21700-50S-02',
    norm: 30,
    manufacturer: 'Samsung',
    cell_code: '50S',
};
// The prismatic cards: a cell whose factory nobody here has written down.
const PRISMATIC = {
    id: '3',
    name: 'PRO-6S1P-330-29AH-01',
    norm: 12,
    manufacturer: null,
    cell_code: '29AH',
};

describe('BatteryPicker', () => {
    it('lists the active models', () => {
        render(<BatteryPicker batteries={[EVE, SAMSUNG]} selectedId="" onSelect={vi.fn()} />);

        expect(screen.getByRole('button', { name: EVE.name })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: SAMSUNG.name })).toBeInTheDocument();
    });

    it('draws one chip per manufacturer the cards actually name', () => {
        render(<BatteryPicker batteries={[EVE, SAMSUNG]} selectedId="" onSelect={vi.fn()} />);

        expect(screen.getByRole('button', { name: 'Усі' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'EVE' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Samsung' })).toBeInTheDocument();
        // The chip that used to be here and matched nothing.
        expect(screen.queryByRole('button', { name: 'Molicel' })).not.toBeInTheDocument();
        // And no group for cards that all name their maker.
        expect(screen.queryByRole('button', { name: 'Інші' })).not.toBeInTheDocument();
    });

    it('filters on the manufacturer the card carries', async () => {
        render(
            <BatteryPicker
                batteries={[EVE, SAMSUNG, PRISMATIC]}
                selectedId=""
                onSelect={vi.fn()}
            />,
        );

        await userEvent.click(screen.getByRole('button', { name: 'EVE' }));

        expect(screen.getByRole('button', { name: EVE.name })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: SAMSUNG.name })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: PRISMATIC.name })).not.toBeInTheDocument();
    });

    it('gathers the cards with no manufacturer under «Інші»', async () => {
        render(
            <BatteryPicker
                batteries={[EVE, SAMSUNG, PRISMATIC]}
                selectedId=""
                onSelect={vi.fn()}
            />,
        );

        await userEvent.click(screen.getByRole('button', { name: 'Інші' }));

        expect(screen.getByRole('button', { name: PRISMATIC.name })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: EVE.name })).not.toBeInTheDocument();
    });

    it('draws no chips at all when one maker covers every card', () => {
        render(<BatteryPicker batteries={[EVE]} selectedId="" onSelect={vi.fn()} />);

        expect(screen.queryByRole('button', { name: 'Усі' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'EVE' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: EVE.name })).toBeInTheDocument();
    });

    it('says which tag went empty under the foreman, and puts the whole list back', async () => {
        // The only way a chip can empty now: the list is refetched while the
        // tablet is open and the card it was derived from has been switched off.
        const { rerender } = render(
            <BatteryPicker batteries={[EVE, SAMSUNG]} selectedId="" onSelect={vi.fn()} />,
        );

        await userEvent.click(screen.getByRole('button', { name: 'Samsung' }));
        rerender(<BatteryPicker batteries={[EVE]} selectedId="" onSelect={vi.fn()} />);

        expect(screen.getByText('За тегом порожньо')).toBeInTheDocument();
        expect(screen.getByText(/тегом «Samsung»/)).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Показати всі' }));
        expect(screen.getByRole('button', { name: EVE.name })).toBeInTheDocument();
    });

    it('names the real problem when no model is active at all', () => {
        // Nothing the foreman can do from this screen, so there is no button —
        // what he needs is to know it is not his tablet being broken.
        render(<BatteryPicker batteries={[]} selectedId="" onSelect={vi.fn()} />);

        expect(screen.getByText('Активних моделей немає')).toBeInTheDocument();
        expect(screen.getByText(/панелі керування/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Показати всі' })).not.toBeInTheDocument();
    });
});

describe('BatteryPicker colours («Ж-8»)', () => {
    it('draws each model with the dot of its colour, and an outline when it has none', () => {
        render(
            <BatteryPicker
                batteries={[{ ...SAMSUNG, color: { bg: '#226e36', fg: '#ffffff' } }, EVE]}
                selectedId=""
                onSelect={vi.fn()}
            />,
        );

        const dots = screen.getAllByTestId('battery-dot');
        expect(dots).toHaveLength(2);
        expect(dots.filter((dot) => dot.getAttribute('style') === null)).toHaveLength(1);
        expect(dots.find((dot) => dot.getAttribute('style') !== null)).toHaveStyle({
            backgroundColor: '#226e36',
        });
    });
});
