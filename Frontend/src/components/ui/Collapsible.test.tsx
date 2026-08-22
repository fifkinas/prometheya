import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';

import { Collapsible } from './Collapsible';

/**
 * «Огляд» was ten panels in a column and the director scrolled past the salary
 * rates to reach the roster. The fold is what makes that screen readable, so
 * the two things it promises are pinned here: the body is genuinely absent
 * while folded (half of these panels run their own queries), and the choice
 * survives leaving the screen — a fold that forgets is worse than none.
 */
const BODY = 'Вміст секції';

const renderFold = (props?: { defaultOpen?: boolean; storageKey?: string }) =>
    render(
        <Collapsible
            title="Ставки для розрахунку ЗП"
            storageKey={props?.storageKey ?? 'test_fold'}
            {...(props?.defaultOpen !== undefined ? { defaultOpen: props.defaultOpen } : {})}
        >
            <p>{BODY}</p>
        </Collapsible>,
    );

describe('Collapsible', () => {
    beforeEach(() => {
        window.localStorage.clear();
    });

    it('starts folded, and the body is not in the document at all', () => {
        renderFold();

        expect(screen.getByRole('button', { name: /Ставки/ })).toHaveAttribute(
            'aria-expanded',
            'false',
        );
        expect(screen.queryByText(BODY)).not.toBeInTheDocument();
    });

    it('opens on the header and says so', async () => {
        renderFold();

        await userEvent.click(screen.getByRole('button', { name: /Ставки/ }));

        expect(screen.getByText(BODY)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Ставки/ })).toHaveAttribute(
            'aria-expanded',
            'true',
        );
    });

    it('remembers the choice for the next visit', async () => {
        const first = renderFold({ storageKey: 'director_fold_rates' });
        await userEvent.click(screen.getByRole('button', { name: /Ставки/ }));
        first.unmount();

        renderFold({ storageKey: 'director_fold_rates' });

        expect(screen.getByText(BODY)).toBeInTheDocument();
    });

    it('honours defaultOpen only until something has been remembered', async () => {
        const first = renderFold({ storageKey: 'director_fold_output', defaultOpen: true });
        expect(screen.getByText(BODY)).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: /Ставки/ }));
        first.unmount();

        renderFold({ storageKey: 'director_fold_output', defaultOpen: true });

        expect(screen.queryByText(BODY)).not.toBeInTheDocument();
    });
});
