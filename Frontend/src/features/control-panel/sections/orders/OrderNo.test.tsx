import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { sentence } from '@/test/text';
import { OrderNo, OrderNos } from './OrderNo';

describe('OrderNo', () => {
    it('sets the sign in the sans face and the digits in mono with tabular figures', () => {
        render(<OrderNo id={418} />);
        const whole = screen.getByText(sentence('№ 418'));
        expect(whole).toHaveClass('whitespace-nowrap');
        expect(screen.getByText('№')).toHaveClass('font-sans');
        expect(screen.getByText('№')).not.toHaveClass('font-mono');
        expect(screen.getByText('418')).toHaveClass('font-mono', 'tabular-nums');
    });

    it('never breaks a line between the sign and the digits', () => {
        render(<OrderNo id={7} />);
        expect(screen.getByText(sentence('№ 7')).textContent).toBe('№ 7');
    });

    it('lists several numbers joined by a comma', () => {
        render(
            <p>
                <OrderNos ids={[38, 40, 41]} />
            </p>,
        );
        expect(screen.getByText(sentence('№ 38, № 40, № 41'))).toBeInTheDocument();
        expect(screen.getAllByText('№')).toHaveLength(3);
    });
});
