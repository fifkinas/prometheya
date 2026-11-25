import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { Combobox, type ComboboxGroup } from './Combobox';

/**
 * The WAI-ARIA combobox («У-9a»): the field keeps the focus, the arrows move
 * the active option, Enter picks it, Escape closes; an inactive option says
 * why under it and cannot be picked; one trailing action row.
 */

interface Cell {
    id: number;
    name: string;
    gone?: boolean;
}

const CELLS: Cell[] = [
    { id: 1, name: 'EVE 50E' },
    { id: 2, name: 'EVE 50PL', gone: true },
    { id: 3, name: 'Samsung 50S' },
];

function Harness({ onPick, onAction }: { onPick: (c: Cell) => void; onAction?: () => void }) {
    const [value, setValue] = useState('');
    const match = (text: string): ComboboxGroup<Cell>[] => {
        const found = CELLS.filter((c) => c.name.toLowerCase().includes(text.toLowerCase()));
        return [
            { heading: 'EVE', items: found.filter((c) => c.name.startsWith('EVE')) },
            { heading: 'Samsung', items: found.filter((c) => c.name.startsWith('Samsung')) },
        ].filter((g) => g.items.length > 0);
    };
    return (
        <Combobox<Cell>
            label="Комірка"
            value={value}
            onValueChange={setValue}
            match={match}
            optionKey={(c) => c.id}
            renderOption={(c) => c.name}
            onPick={onPick}
            inactiveReason={(c) => (c.gone ? 'Знято з виробництва' : null)}
            action={onAction ? { label: 'Створити комірку', onSelect: onAction } : undefined}
        />
    );
}

describe('Combobox', () => {
    it('opens on typing with the first option active, moves with the arrows and picks on Enter', async () => {
        const user = userEvent.setup();
        const onPick = vi.fn();
        render(<Harness onPick={onPick} />);
        const field = screen.getByRole('combobox', { name: 'Комірка' });
        await user.click(field);
        await user.keyboard('50');

        expect(field).toHaveAttribute('aria-expanded', 'true');
        expect(screen.getByRole('group', { name: 'EVE' })).toBeInTheDocument();
        const first = screen.getByRole('option', { name: /EVE 50E/ });
        expect(first).toHaveAttribute('aria-selected', 'true');
        expect(field).toHaveAttribute('aria-activedescendant', first.id);

        // The arrows walk every row, the inactive one too: two steps reach Samsung.
        await user.keyboard('{ArrowDown}{ArrowDown}{Enter}');
        expect(onPick).toHaveBeenCalledWith(CELLS[2]);
        expect(field).toHaveAttribute('aria-expanded', 'false');
        expect(field).toHaveFocus();
    });

    it('an inactive option says why and cannot be picked', async () => {
        const user = userEvent.setup();
        const onPick = vi.fn();
        render(<Harness onPick={onPick} />);
        await user.click(screen.getByRole('combobox', { name: 'Комірка' }));
        await user.keyboard('50pl');

        const option = screen.getByRole('option', { name: /EVE 50PL/ });
        expect(option).toHaveAttribute('aria-disabled', 'true');
        expect(option).toHaveTextContent('Знято з виробництва');
        await user.click(option);
        await user.keyboard('{Enter}');
        expect(onPick).not.toHaveBeenCalled();
    });

    it('Escape closes the list; the trailing action row is picked like an option', async () => {
        const user = userEvent.setup();
        const onAction = vi.fn();
        render(<Harness onPick={vi.fn()} onAction={onAction} />);
        const field = screen.getByRole('combobox', { name: 'Комірка' });
        await user.click(field);
        await user.keyboard('samsung');
        await user.keyboard('{Escape}');
        expect(field).toHaveAttribute('aria-expanded', 'false');

        await user.keyboard('{ArrowDown}');
        expect(field).toHaveAttribute('aria-expanded', 'true');
        await user.click(screen.getByRole('option', { name: 'Створити комірку' }));
        expect(onAction).toHaveBeenCalledTimes(1);
    });
});
