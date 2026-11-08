import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import ChangesCard from './ChangesCard';
import * as fx from './overviewFixtures';
import { PHONE_LINES, visibleChanges } from './overviewWords';
import { answered, failed } from './testQuery';

describe('ChangesCard', () => {
    it('shows the whole list on the desktop and three plus «ще N» on the phone', () => {
        render(<ChangesCard changes={answered(fx.changes())} />);
        const entries = screen.getAllByRole('listitem');
        // Seven entries, all drawn; from the fourth on they are hidden below `md:`.
        expect(entries).toHaveLength(7);
        expect(entries.slice(0, PHONE_LINES).every((li) => !li.className.includes('hidden'))).toBe(
            true,
        );
        expect(
            entries.slice(PHONE_LINES).every((li) => li.className.includes('hidden md:grid')),
        ).toBe(true);
        // «ще N» is the phone's alone, under the list: the desktop has nothing left over.
        expect(screen.getByText('ще 4').closest('p')).toHaveClass('md:hidden');
        expect(screen.queryByText(/^ще [0-35-9]/)).not.toBeInTheDocument();
        expect(entries[0]).toHaveTextContent(
            '07.11Зміна: Явку можна змінити кільком людям одразу.',
        );
        // A long sentence wraps; nothing in the card is cut with an ellipsis.
        expect(entries.every((li) => !li.innerHTML.includes('truncate'))).toBe(true);
    });

    it('turns «ще N» and «Усі» into the way to the section when there is one', async () => {
        const onOpenAll = vi.fn();
        render(<ChangesCard changes={answered(fx.changes())} onOpenAll={onOpenAll} />);
        await userEvent.click(screen.getByRole('button', { name: 'ще 4' }));
        await userEvent.click(screen.getByRole('button', { name: 'Усі' }));
        expect(onOpenAll).toHaveBeenCalledTimes(2);
    });

    it('keeps «ще N» as plain words without a way there', () => {
        render(<ChangesCard changes={answered(fx.changes())} />);
        expect(screen.queryByRole('button', { name: 'ще 4' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Усі' })).not.toBeInTheDocument();
    });

    it('says there are no changes yet', () => {
        render(<ChangesCard changes={answered({ ...fx.changes(), entries: [] })} />);
        expect(screen.getByText('Нововведень ще немає.')).toBeInTheDocument();
    });

    it('names a failed read', () => {
        render(<ChangesCard changes={failed()} />);
        expect(screen.getByRole('alert')).toHaveTextContent('нововведення не прочитано');
    });
});

describe('visibleChanges', () => {
    it('is the first three and the count behind them on the phone', () => {
        expect(visibleChanges([1, 2, 3, 4, 5, 6, 7], PHONE_LINES)).toEqual({
            shown: [1, 2, 3],
            more: 4,
        });
        expect(visibleChanges([1, 2], PHONE_LINES)).toEqual({ shown: [1, 2], more: 0 });
    });
});

describe('ChangesCard with a body missing its lists', () => {
    it('says there are no changes instead of throwing', () => {
        render(
            <ChangesCard
                changes={answered({
                    entries: undefined,
                    sections: undefined,
                } as unknown as ReturnType<typeof fx.changes>)}
            />,
        );
        expect(screen.getByText('Нововведень ще немає.')).toBeInTheDocument();
    });
});
