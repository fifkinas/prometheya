import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { Combobox, type ComboboxGroup, type ComboboxOptionAction } from './Combobox';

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

const LONG_REASON =
    'Знято з виробництва 12.11.2026 — замість неї бригадир ставить іншу комірку; залишки на складі списано.';

function Harness({
    onPick,
    onAction,
    optionAction,
}: {
    onPick: (c: Cell) => void;
    onAction?: () => void;
    optionAction?: (c: Cell) => ComboboxOptionAction | null;
}) {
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
            inactiveReason={(c) => (c.gone ? LONG_REASON : null)}
            optionAction={optionAction}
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
        expect(option).toHaveTextContent(LONG_REASON);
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

    describe('an inactive option («Щ-8»)', () => {
        async function openOn(text: string) {
            const user = userEvent.setup();
            const onPick = vi.fn();
            render(<Harness onPick={onPick} />);
            const field = screen.getByRole('combobox', { name: 'Комірка' });
            await user.click(field);
            await user.keyboard(text);
            return { user, onPick, field };
        }

        it('is dimmed and says its reason in full as a second line', async () => {
            await openOn('50');
            const option = screen.getByRole('option', { name: /EVE 50PL/ });

            expect(within(option).getByText('EVE 50PL')).toHaveClass('text-ink-subtle');
            const reason = within(option).getByText(LONG_REASON);
            expect(reason).toHaveClass('whitespace-normal', 'text-ink-muted');
            expect(reason.tagName).toBe('P');
        });

        it('takes no highlight from the pointer: the lit row stays where it was', async () => {
            const { user } = await openOn('50');
            const first = screen.getByRole('option', { name: /EVE 50E/ });
            const gone = screen.getByRole('option', { name: /EVE 50PL/ });

            await user.hover(gone);

            expect(gone).toHaveAttribute('aria-selected', 'false');
            expect(gone).not.toHaveClass('bg-surface-hover');
            expect(first).toHaveAttribute('aria-selected', 'true');
        });

        it('the arrows rest on it unlit; Enter only repeats the reason and keeps the list', async () => {
            const { user, onPick, field } = await openOn('50');
            const gone = screen.getByRole('option', { name: /EVE 50PL/ });

            await user.keyboard('{ArrowDown}');
            expect(field).toHaveAttribute('aria-activedescendant', gone.id);
            expect(gone).toHaveAttribute('aria-selected', 'false');
            expect(gone).toHaveAttribute('aria-disabled', 'true');

            await user.keyboard('{Enter}');
            expect(onPick).not.toHaveBeenCalled();
            expect(field).toHaveAttribute('aria-expanded', 'true');
            expect(screen.getByRole('status')).toHaveTextContent(LONG_REASON);

            // The next arrow goes on to Samsung, which Enter picks.
            await user.keyboard('{ArrowDown}{Enter}');
            expect(onPick).toHaveBeenCalledWith(CELLS[2]);
            expect(screen.getByRole('status')).toBeEmptyDOMElement();
        });

        it('a tap keeps the list open and repeats the reason under the field', async () => {
            const { user, onPick, field } = await openOn('50');

            await user.click(screen.getByRole('option', { name: /EVE 50PL/ }));

            expect(onPick).not.toHaveBeenCalled();
            expect(field).toHaveAttribute('aria-expanded', 'true');
            expect(field).toHaveFocus();
            expect(screen.getByRole('status')).toHaveTextContent(LONG_REASON);

            // A new text is a new question: the repeated reason leaves.
            await user.keyboard('{Backspace}');
            expect(screen.getByRole('status')).toBeEmptyDOMElement();
        });

        it('offers the caller’s way out beside the repeated reason (the swap’s seam)', async () => {
            const user = userEvent.setup();
            const onSelect = vi.fn();
            render(
                <Harness
                    onPick={vi.fn()}
                    optionAction={(c) => ({ label: `Замінити ${c.name}…`, onSelect })}
                />,
            );
            const field = screen.getByRole('combobox', { name: 'Комірка' });
            await user.click(field);
            await user.keyboard('50');
            expect(screen.queryByRole('button', { name: /Замінити/ })).toBeNull();

            await user.click(screen.getByRole('option', { name: /EVE 50PL/ }));
            await user.click(screen.getByRole('button', { name: 'Замінити EVE 50PL…' }));

            expect(onSelect).toHaveBeenCalledTimes(1);
            expect(field).toHaveAttribute('aria-expanded', 'false');
        });
    });
});
