import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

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

        expect(screen.getByText('Зміна: чернетка')).toBeInTheDocument();
        expect(screen.getByText(/Зберегти зміну/)).toBeInTheDocument();
    });

    it('tells a foreman who has handed in when it leaves and how to stop it', () => {
        // «Здана» on its own does not answer the question the foreman actually
        // has at 16:00, which is whether there is still time to fix something.
        render(<ShiftStatusBar status="closed" />);

        expect(screen.getByText('Зміна: здана')).toBeInTheDocument();
        expect(screen.getByText(/17:40/)).toBeInTheDocument();
        expect(screen.getByText(/Відкликати звіти/)).toBeInTheDocument();
    });

    it('says an exported shift is already on Drive and what a recall costs', () => {
        render(<ShiftStatusBar status="exported" />);

        expect(screen.getByText('Зміна: вивантажена')).toBeInTheDocument();
        expect(screen.getByText(/нова корекція/)).toBeInTheDocument();
    });

    it('reads an unknown status as a draft rather than inventing a fourth state', () => {
        // The panel opens on `draft` before a shift row exists. A blank strip,
        // or a state name nobody in the plant has heard of, would be the worse
        // way to be wrong about a value the server should never send.
        render(<ShiftStatusBar status="something-new" />);

        expect(screen.getByText('Зміна: чернетка')).toBeInTheDocument();
    });

    it('is announced, so the state is not carried by colour alone', () => {
        render(<ShiftStatusBar status="closed" />);

        expect(screen.getByRole('status')).toHaveTextContent('Зміна: здана');
    });
});
