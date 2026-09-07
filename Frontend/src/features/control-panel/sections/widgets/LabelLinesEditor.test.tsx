import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import type { BatteryLabelLine } from '@/api/director.api';
import LabelLinesEditor from './LabelLinesEditor';

/** What the constructor works out from the cell, for the button to offer. */
const DERIVED: BatteryLabelLine[] = [
    { label: 'Ємність', value: '15 Ah' },
    { label: 'Напруга', value: '22,2 В' },
];

/**
 * The lines that print on the 58×40 sticker, and the two things the editor
 * says about them that nothing else can.
 *
 * «Підставити з конструктора» is a SUGGESTION and never a computation (owner,
 * 05.09.2026): what it writes are ordinary editable rows from that moment on,
 * so a cell's capacity corrected in the directory next month does not silently
 * restate what is already on a pallet.
 */
describe('the label lines of a card', () => {
    it('fills the empty rows from the constructor and appends what is missing', async () => {
        const onChange = vi.fn();
        const user = userEvent.setup();
        render(
            <LabelLinesEditor
                lines={[{ label: 'Ємність', value: '' }]}
                onChange={onChange}
                derived={DERIVED}
            />,
        );

        await user.click(screen.getByRole('button', { name: /Підставити з конструктора/ }));

        expect(onChange).toHaveBeenCalledWith([
            { label: 'Ємність', value: '15 Ah' },
            { label: 'Напруга', value: '22,2 В' },
        ]);
    });

    it('does not overwrite a value somebody corrected by hand', async () => {
        // Pressing it twice therefore changes nothing the second time, and a
        // director who wrote «10,8В» without the space does not lose that to a
        // stray click.
        const onChange = vi.fn();
        const user = userEvent.setup();
        render(
            <LabelLinesEditor
                lines={[{ label: 'Напруга', value: '22,2В' }]}
                onChange={onChange}
                derived={DERIVED}
            />,
        );

        await user.click(screen.getByRole('button', { name: /Підставити з конструктора/ }));

        expect(onChange).toHaveBeenCalledWith([
            { label: 'Напруга', value: '22,2В' },
            { label: 'Ємність', value: '15 Ah' },
        ]);
    });

    it('says why there is nothing to offer, instead of hiding the button', () => {
        // A director who saw it on one card and not on the next needs to be
        // told which cell is short of which measurement.
        render(
            <LabelLinesEditor
                lines={[]}
                onChange={vi.fn()}
                derivedDisabledReason="Для P42A у довіднику не вказано ємність"
            />,
        );

        expect(screen.getByText(/Для P42A у довіднику не вказано ємність/)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Підставити з конструктора/ })).toBeDisabled();
    });

    it('counts the rows that will print, not the rows on screen', () => {
        // The renderer drops every row whose caption or value is empty, so a
        // card with three rows of which one is blank prints two and fits.
        render(
            <LabelLinesEditor
                lines={[
                    { label: 'Ємність', value: '15 Ah' },
                    { label: 'Напруга', value: '' },
                    { label: 'Струм', value: '45 А' },
                ]}
                onChange={vi.fn()}
            />,
        );

        expect(screen.getByText(/Друкуються 2 рядки, вміщується 8/)).toBeInTheDocument();
    });

    it('warns when more rows are filled in than the roll takes', () => {
        // Eight is measured off the 58×40 roll, not chosen: `plan_label` shrinks
        // the type until the block fits and refuses the ninth row outright, and
        // a refusal after the fact is worse than a count while typing.
        render(
            <LabelLinesEditor
                lines={Array.from({ length: 9 }, (_, index) => ({
                    label: `Рядок ${index + 1}`,
                    value: 'є',
                }))}
                onChange={vi.fn()}
            />,
        );

        const counter = screen.getByText(/Друкується 9 рядків, вміщується 8/);
        expect(counter).toBeInTheDocument();
        expect(counter.className).toContain('text-danger');
    });
});
