import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { ShiftStatusBar } from './ShiftStatusBar';

/**
 * Where the shift is, said in words.
 *
 * The state used to be a coloured dot beside eleven grey characters in the
 * sticky bar, and that span was `hidden sm:flex` — so on a phone nothing on the
 * screen named the state at all and the foreman read it off which of two words
 * the save button had chosen. These tests are about a person finding the answer
 * without having to interpret a button.
 */

describe('ShiftStatusBar', () => {
    it('says a draft has not been handed in yet, and what to press', () => {
        render(<ShiftStatusBar status="draft" />);

        expect(screen.getByRole('status')).toHaveTextContent('Зміна: чернетка');
        expect(screen.getByText(/Зберегти зміну/)).toBeInTheDocument();
    });

    it('tells a foreman who has handed in when it leaves and how to stop it', () => {
        // «Здана» on its own does not answer the question the foreman actually
        // has at 16:00, which is whether there is still time to fix something.
        render(<ShiftStatusBar status="closed" />);

        expect(screen.getByRole('status')).toHaveTextContent('Зміна: здана');
        expect(screen.getByText(/17:40/)).toBeInTheDocument();
        expect(screen.getByText(/Відкликати звіти/)).toBeInTheDocument();
    });

    it('proves the handover by naming the time it happened', () => {
        // «Здана» is a word; a time is evidence. The foreman who reported
        // «нажимаю здати, а нічого не відбувається» had no way to tell a
        // successful submit from a silent one.
        render(<ShiftStatusBar status="closed" submittedAt="2026-08-26T07:16:07+03:00" />);

        expect(screen.getByRole('status')).toHaveTextContent(/Зміна: здана о \d{2}:\d{2}/);
    });

    it('carries the recall itself, away from the sticky bar the thumb just used', async () => {
        // Shift #491 was submitted at 07:16:07 and recalled at 07:16:10 by the
        // same foreman: «Відкликати» rendered into the action bar the instant
        // the submit landed, under a finger that had just tapped twice in that
        // exact band. It belongs up here, beside the sentence explaining it.
        const onRecall = vi.fn();
        render(<ShiftStatusBar status="closed" onRecall={onRecall} />);

        await userEvent.click(screen.getByRole('button', { name: /Відкликати звіти/ }));
        expect(onRecall).toHaveBeenCalledTimes(1);
    });

    it('offers nothing to recall while the shift is still a draft', () => {
        const onRecall = vi.fn();
        render(<ShiftStatusBar status="draft" onRecall={onRecall} />);

        expect(screen.queryByRole('button')).not.toBeInTheDocument();
    });

    it('says an exported shift is already on Drive and what a recall costs', () => {
        render(<ShiftStatusBar status="exported" />);

        expect(screen.getByRole('status')).toHaveTextContent('Зміна: вивантажена');
        expect(screen.getByText(/нова корекція/)).toBeInTheDocument();
    });

    it('reads an unknown status as a draft rather than inventing a fourth state', () => {
        // The panel opens on `draft` before a shift row exists. A blank strip,
        // or a state name nobody in the plant has heard of, would be the worse
        // way to be wrong about a value the server should never send.
        render(<ShiftStatusBar status="something-new" />);

        expect(screen.getByRole('status')).toHaveTextContent('Зміна: чернетка');
    });

    // «ДФ-1» (owner, 02.10.2026): a shift closed by «Моя явка сьогодні» and
    // never handed in. Read as «здана» it had no time to prove it and sent the
    // holder to recall a report nobody wrote.
    it('says a self-marked shift holds only that mark, and opens it for the crew', async () => {
        const onRecall = vi.fn();
        render(<ShiftStatusBar status="closed" submittedAt={null} onRecall={onRecall} />);

        expect(screen.getByRole('status')).toHaveTextContent('Зміна: відмічено лише вас');
        expect(screen.getByText(/бригаду в цій зміні не відмічено/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Відкликати/ })).not.toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Відкрити зміну для бригади' }));
        expect(onRecall).toHaveBeenCalledTimes(1);
    });

    it('still reads a handed-in shift as handed in, with its time', () => {
        render(<ShiftStatusBar status="closed" submittedAt="2026-10-02T16:10:00+03:00" />);

        expect(screen.getByRole('status')).toHaveTextContent(/Зміна: здана о \d{2}:\d{2}/);
        expect(screen.queryByText(/відмічено лише вас/)).not.toBeInTheDocument();
    });

    it('is announced, so the state is not carried by colour alone', () => {
        render(<ShiftStatusBar status="closed" />);

        expect(screen.getByRole('status')).toHaveTextContent('Зміна: здана');
    });

    it('names the day and the crew under the heading («Р-27» pass 2)', () => {
        render(<ShiftStatusBar status="draft" day="2026-11-06" people={11} />);

        expect(screen.getByText('пт 06.11 · 11 людей')).toBeInTheDocument();
        expect(screen.getByRole('heading', { name: 'Зміна:' })).toBeInTheDocument();
    });
});
