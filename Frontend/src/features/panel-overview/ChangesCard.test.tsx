import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import ChangesCard from './ChangesCard';
import * as fx from './overviewFixtures';
import { PHONE_LINES, visibleChanges } from './overviewWords';
import { answered, failed } from './testQuery';

describe('ChangesCard', () => {
    it('shows five lines on the desktop and three on the phone, each with «ще N»', () => {
        render(<ChangesCard changes={answered(fx.changes())} />);
        const lines = screen.getAllByRole('listitem').filter((li) => li.querySelector('span'));
        // Seven entries: five drawn, the fourth and fifth hidden below `md:`.
        const entries = lines.filter((li) => !/^ще \d+$/.test(li.textContent ?? ''));
        expect(entries).toHaveLength(5);
        expect(entries.slice(0, PHONE_LINES).every((li) => !li.className.includes('hidden'))).toBe(
            true,
        );
        expect(
            entries.slice(PHONE_LINES).every((li) => li.className.includes('hidden md:grid')),
        ).toBe(true);
        // Under the list, not in it, so a short card never clips them: the phone's
        // «ще 4» is hidden from `md:`, the desktop's «ще 2» below it.
        expect(screen.getByText('ще 4').closest('p')).toHaveClass('md:hidden');
        expect(screen.getByText('ще 2').closest('p')).toHaveClass('hidden', 'md:block');
        expect(entries[0]).toHaveTextContent(
            '07.11Зміна: Явку можна змінити кільком людям одразу.',
        );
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
