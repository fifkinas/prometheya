import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import NormBar from './NormBar';

describe('NormBar', () => {
    it('stops the bar at its end over 100 % and keeps the real figure', () => {
        render(<NormBar percent={137.4} />);

        // The bar is full and no wider; the figure says how far past it.
        expect(screen.getByTestId('norm-fill')).toHaveStyle({ width: '100%' });
        expect(screen.getByText('137%')).toBeInTheDocument();
        expect(screen.getByRole('meter')).toHaveAttribute('aria-valuetext', '137%');
    });

    it('draws a partial bar at the share it is given', () => {
        render(<NormBar percent={42} />);

        expect(screen.getByTestId('norm-fill')).toHaveStyle({ width: '42%' });
        expect(screen.getByText('42%')).toBeInTheDocument();
    });

    it('says «норму не задано» for no norm and never draws 0 %', () => {
        render(<NormBar percent={null} withoutNorm={6} />);

        expect(screen.getByText('норму не задано')).toBeInTheDocument();
        expect(screen.queryByRole('meter')).not.toBeInTheDocument();
        expect(screen.queryByText(/0\s?%/)).not.toBeInTheDocument();
    });

    it('names the units counted against cards without a norm beside the figure', () => {
        render(<NormBar percent={90} withoutNorm={4} />);

        expect(screen.getByText('+4 шт. без норми')).toBeInTheDocument();
    });
});
