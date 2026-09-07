import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { CatalogThumb } from './CatalogThumb';

/**
 * A catalogue of eighteen articles is mostly cards with no picture yet, so the
 * empty tile is the normal state and not a placeholder for a missing feature.
 * Everything here guards the moment one takes over from the other.
 */
describe('CatalogThumb', () => {
    it('draws the picture when the card has one', () => {
        const { container } = render(
            <CatalogThumb
                src="/api/v1/catalog/battery/12/photo/thumb?v=abc"
                label="PRO-6S3P-21700-50S-01"
            />,
        );

        const img = container.querySelector('img');
        expect(img).toHaveAttribute('src', '/api/v1/catalog/battery/12/photo/thumb?v=abc');
        // A real alt, unlike Avatar's empty one: a row of grey rectangles is
        // not navigable by anyone who cannot see them.
        expect(img).toHaveAttribute('alt', 'PRO-6S3P-21700-50S-01');
        expect(img).toHaveAttribute('loading', 'lazy');
    });

    it('says «Без фото» when the card has none', () => {
        const { container } = render(<CatalogThumb label="PRO-6S3P-21700-50S-01" />);

        expect(container.querySelector('img')).toBeNull();
        expect(screen.getByText('Без фото')).toBeInTheDocument();
    });

    it('falls back to the empty tile when the file will not load', () => {
        // Not an error tile: a card whose file 404s and a card that never had
        // one look the same to the person and are fixed the same way.
        const { container } = render(
            <CatalogThumb src="/api/v1/catalog/battery/12/photo/thumb?v=gone" label="PRO-1" />,
        );

        const img = container.querySelector('img');
        expect(img).not.toBeNull();
        fireEvent.error(img!);

        expect(container.querySelector('img')).toBeNull();
        expect(screen.getByText('Без фото')).toBeInTheDocument();
    });

    it('tries again once the file is replaced under a new digest', () => {
        // The whole reason the broken URL is remembered rather than a boolean:
        // a director who replaces a bad export must see the new one without
        // reloading the page.
        const { container, rerender } = render(
            <CatalogThumb src="/api/v1/catalog/battery/12/photo/thumb?v=old" label="PRO-1" />,
        );
        fireEvent.error(container.querySelector('img')!);
        expect(container.querySelector('img')).toBeNull();

        rerender(<CatalogThumb src="/api/v1/catalog/battery/12/photo/thumb?v=new" label="PRO-1" />);
        expect(container.querySelector('img')).toHaveAttribute(
            'src',
            '/api/v1/catalog/battery/12/photo/thumb?v=new',
        );
    });
});
