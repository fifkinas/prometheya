import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import BatteryName from './BatteryName';

/**
 * «Ж-8»: the one component every picker draws a battery's name with. The
 * colour is the server's `{bg, fg}`; this only paints it, and a card with no
 * colour keeps its place in the line instead of losing the swatch.
 */
describe('BatteryName', () => {
    it('draws a dot in the card colour before the name', () => {
        render(
            <BatteryName name="PRO-6S3P-21700-50S-01" color={{ bg: '#226e36', fg: '#ffffff' }} />,
        );

        expect(screen.getByText('PRO-6S3P-21700-50S-01')).toBeInTheDocument();
        expect(screen.getByTestId('battery-dot')).toHaveStyle({ backgroundColor: '#226e36' });
    });

    it('keeps an outlined dot for a card with no colour', () => {
        render(<BatteryName name="Li-ion-3S4P" color={null} />);

        const dot = screen.getByTestId('battery-dot');
        expect(dot.getAttribute('style')).toBeNull();
        expect(dot.className).toContain('border-line-strong');
    });

    it('paints the pill with the background and the text colour together', () => {
        render(
            <BatteryName
                name="PRO-6S3P-21700-EVE50E-02"
                color={{ bg: '#f0b54a', fg: '#111111' }}
                variant="pill"
            />,
        );

        expect(screen.getByTestId('battery-pill')).toHaveStyle({
            backgroundColor: '#f0b54a',
            color: '#111111',
        });
    });

    it('draws a neutral pill on the surface token when there is no colour', () => {
        render(<BatteryName name="Li-ion-3S4P" variant="pill" />);

        const pill = screen.getByTestId('battery-pill');
        expect(pill.getAttribute('style')).toBeNull();
        expect(pill.className).toContain('bg-surface-raised');
    });

    it('writes the revision as two digits', () => {
        render(<BatteryName name="PRO-6S3P-21700-EVE50E" revision={2} />);

        expect(screen.getByText('рев. 02')).toBeInTheDocument();
    });
});
