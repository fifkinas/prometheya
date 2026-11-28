import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { StationBatch } from '@/api/production.api';
import { luhnDigit } from '@/lib/serial';

import BatchPanel from './BatchPanel';

const serialOf = (n: number) => {
    const body = String(n).padStart(9, '0');
    return body + luhnDigit(body);
};

function batchOf(printed: number, scanned: number, refused: number): StationBatch {
    const labels: StationBatch['labels'] = [];
    for (let i = 0; i < printed; i++) {
        const state = i < scanned ? 'scanned' : i < scanned + refused ? 'refused' : 'waiting';
        labels.push({ serial: serialOf(289 + i), state });
    }
    return {
        printed,
        scanned,
        refused,
        waiting: printed - scanned - refused,
        printed_at: '11:52',
        labels,
    };
}

describe('BatchPanel («Р-27»)', () => {
    it('says the run in parts that wrap whole and draws one tile per label', () => {
        render(<BatchPanel batch={batchOf(20, 3, 1)} />);

        const heading = screen.getByTestId('station-batch-heading');
        expect(heading).toHaveTextContent('Партія 20· відскановано 3· відмова 1· чекають 16');
        // «Р-27s»: one row where it fits; it wraps between its parts, never mid-count.
        expect(heading).toHaveClass('flex-wrap', '[&>*]:whitespace-nowrap');
        const tiles = within(
            screen.getByRole('list', { name: 'Етикетки партії в порядку сканування' }),
        ).getAllByRole('listitem');
        expect(tiles).toHaveLength(20);
        expect(tiles.filter((t) => t.dataset.state === 'scanned')).toHaveLength(3);
        expect(tiles.filter((t) => t.dataset.state === 'refused')).toHaveLength(1);
        expect(tiles[0]).toHaveAccessibleName(/^№ \d+, відскановано$/);
    });

    it('fills a scanned tile at half strength and a refused one in full', () => {
        render(<BatchPanel batch={batchOf(10, 1, 1)} />);

        const tiles = screen.getAllByRole('listitem');
        // The owner's note on the clip (07.11.2026): the green too loud, the red right.
        expect(tiles[0]?.querySelector('[aria-hidden="true"]')).toHaveClass('bg-batch-ok/50');
        expect(tiles[1]?.querySelector('[aria-hidden="true"]')).toHaveClass('bg-batch-bad');
    });

    it('animates only the tiles that change while the screen is up', () => {
        const { rerender } = render(<BatchPanel batch={batchOf(10, 1, 0)} />);
        expect(document.querySelectorAll('.batch-fill')).toHaveLength(0);

        rerender(<BatchPanel batch={batchOf(10, 2, 0)} />);
        expect(document.querySelectorAll('.batch-fill')).toHaveLength(1);
    });

    it('drops the numbers on a run longer than four rows', () => {
        render(<BatchPanel batch={batchOf(100, 0, 0)} />);
        expect(screen.queryByText('0289')).toBeNull();
        expect(screen.getAllByRole('listitem')).toHaveLength(100);
    });

    it('says when the table has printed nothing today', () => {
        render(<BatchPanel batch={null} />);
        expect(screen.getByText('Сьогодні цей стіл ще не друкував етикеток')).toBeInTheDocument();
    });
});
