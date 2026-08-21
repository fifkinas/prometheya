import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { Pagination } from './Pagination';

/**
 * The row of numbers under the journal. Its only hard requirement is that a
 * reader can always tell where they are and how much is left — which is why
 * the first and last page are never the ones collapsed away.
 */

/** The row as a reader sees it. The arrows carry icons, so they read empty. */
function pagesShown(page: number, pageCount: number): string[] {
    const { container, unmount } = render(
        <Pagination page={page} pageCount={pageCount} onChange={vi.fn()} />,
    );
    const nav = container.querySelector('nav');
    const row = [...(nav?.children ?? [])]
        .map((el) => el.textContent ?? '')
        .filter((text) => text !== '');
    unmount();
    return row;
}

describe('the row of pages', () => {
    it('shows every page while they still fit', () => {
        expect(pagesShown(1, 7)).toEqual(['1', '2', '3', '4', '5', '6', '7']);
    });

    it('collapses the middle, never the ends', () => {
        expect(pagesShown(1, 12)).toEqual(['1', '2', '3', '4', '…', '12']);
        expect(pagesShown(6, 12)).toEqual(['1', '…', '5', '6', '7', '…', '12']);
        expect(pagesShown(12, 12)).toEqual(['1', '…', '9', '10', '11', '12']);
    });

    it('spells out a gap of one page instead of hiding it behind an ellipsis', () => {
        // The window around 4 leaves 2 alone between 1 and 3. «1 … 3» is the
        // same width as «1 2 3» and costs the reader a page they could have
        // clicked, so the number wins.
        expect(pagesShown(4, 8)).toEqual(['1', '2', '3', '4', '5', '…', '8']);
        expect(pagesShown(10, 12)).toEqual(['1', '…', '9', '10', '11', '12']);
    });
});

describe('Pagination', () => {
    it('draws nothing when there is nowhere to go', () => {
        const { container } = render(<Pagination page={1} pageCount={1} onChange={vi.fn()} />);
        expect(container).toBeEmptyDOMElement();
    });

    it('marks the page you are on for a screen reader too', () => {
        render(<Pagination page={3} pageCount={5} onChange={vi.fn()} />);

        expect(screen.getByRole('button', { name: 'Сторінка 3' })).toHaveAttribute(
            'aria-current',
            'page',
        );
        expect(screen.getByRole('button', { name: 'Сторінка 2' })).not.toHaveAttribute(
            'aria-current',
        );
    });

    it('reports the page the arrows land on', async () => {
        const onChange = vi.fn();
        const user = userEvent.setup();
        render(<Pagination page={3} pageCount={5} onChange={onChange} />);

        await user.click(screen.getByRole('button', { name: 'Наступна сторінка' }));
        expect(onChange).toHaveBeenLastCalledWith(4);

        await user.click(screen.getByRole('button', { name: 'Попередня сторінка' }));
        expect(onChange).toHaveBeenLastCalledWith(2);
    });

    it('says nothing when the page you clicked is the one you are on', async () => {
        const onChange = vi.fn();
        const user = userEvent.setup();
        render(<Pagination page={3} pageCount={5} onChange={onChange} />);

        await user.click(screen.getByRole('button', { name: 'Сторінка 3' }));

        expect(onChange).not.toHaveBeenCalled();
    });
});
