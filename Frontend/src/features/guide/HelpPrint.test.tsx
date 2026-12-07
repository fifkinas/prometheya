import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

// The symbol itself is not readable in jsdom; the stub keeps the value it was
// asked to encode, which is what a worker's phone would open.
vi.mock('qrcode.react', () => ({
    QRCodeSVG: ({ value }: { value: string }) => <svg data-testid="qr" data-value={value} />,
}));

import HelpPrint from './HelpPrint';

describe('HelpPrint', () => {
    afterEach(() => {
        window.history.replaceState({}, '', '/');
    });

    it('points the phone QR at the address the page was opened on', () => {
        window.history.replaceState({}, '', '/help/print');
        render(<HelpPrint />);
        const values = screen.getAllByTestId('qr').map((qr) => qr.getAttribute('data-value'));
        expect(values).toContain(`${window.location.origin}/help`);
        expect(values).toContain('0000000000');
        expect(screen.getByTestId('help-url')).toHaveTextContent(`${window.location.origin}/help`);
    });

    it('ignores an origin in the query string, so a crafted link cannot reroute the QR', () => {
        window.history.replaceState({}, '', '/help/print?origin=https://evil.example');
        render(<HelpPrint />);
        const values = screen.getAllByTestId('qr').map((qr) => qr.getAttribute('data-value'));
        expect(values).toContain(`${window.location.origin}/help`);
        expect(values.some((value) => value?.includes('evil.example'))).toBe(false);
        expect(screen.getByTestId('help-url')).not.toHaveTextContent('evil.example');
    });

    it('draws three A4 pages: the start of a shift and twelve problems', () => {
        window.history.replaceState({}, '', '/help/print');
        const { container } = render(<HelpPrint />);
        expect(container.querySelectorAll('.guide-print-page')).toHaveLength(3);
        expect(screen.getAllByRole('heading', { level: 1, name: 'Якщо не працює' })).toHaveLength(
            2,
        );
        expect(container.querySelectorAll('article')).toHaveLength(12);
    });
});
