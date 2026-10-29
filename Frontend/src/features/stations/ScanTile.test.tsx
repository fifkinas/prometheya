import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import ScanTile from './ScanTile';

const BASE = {
    serial: '0000000017',
    serialTone: 'text-ink',
    verdict: 'Зварено',
    time: '09:12',
    dateTime: null,
    message: null,
    messageTone: 'text-ink',
} as const;

describe('ScanTile («СК-17»)', () => {
    it("paints the article band in the article's own colour", () => {
        render(
            <ScanTile
                {...BASE}
                article="PRO-6S3P-21700-EVE50E-01"
                color={{ bg: '#1f6f4a', fg: '#ffffff' }}
            />,
        );

        const band = screen.getByTestId('scan-tile-article');
        expect(band).toHaveStyle({ backgroundColor: '#1f6f4a', color: '#ffffff' });
        expect(band).not.toHaveClass('bg-surface-raised');
        expect(band).toHaveTextContent('PRO-6S3P-21700-EVE50E');
        expect(screen.getByText('рев. 01')).toBeInTheDocument();
    });

    it('draws the neutral surface when the article has no colour', () => {
        render(<ScanTile {...BASE} article="PRO-6S3P-21700-EVE50E-01" color={null} />);

        const band = screen.getByTestId('scan-tile-article');
        expect(band).toHaveClass('bg-surface-raised');
        expect(band.getAttribute('style')).toBeNull();
    });

    it('gives a hand-named card no revision and an article-less scan no band', () => {
        const { rerender } = render(<ScanTile {...BASE} article="13S4P Ebike" />);
        expect(screen.getByTestId('scan-tile-article')).toHaveTextContent('13S4P Ebike');
        expect(screen.queryByText(/^рев\./)).toBeNull();

        rerender(<ScanTile {...BASE} article={null} />);
        expect(screen.queryByTestId('scan-tile-article')).toBeNull();
        expect(screen.getByText('0000000017')).toBeInTheDocument();
    });

    it('dims the tile it is told is no longer the answer', () => {
        const { rerender } = render(<ScanTile {...BASE} article="13S4P Ebike" />);
        expect(screen.getByTestId('scan-tile')).not.toHaveClass('opacity-40');

        rerender(<ScanTile {...BASE} article="13S4P Ebike" dimmed />);
        expect(screen.getByTestId('scan-tile')).toHaveClass('opacity-40');
        expect(screen.getByTestId('scan-tile')).toHaveAttribute('data-dimmed', 'true');
    });
});
