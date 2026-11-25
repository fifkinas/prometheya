import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { DotRow } from './DotRow';

describe('DotRow', () => {
    it('gives every group its own hidden separator inside one unbreakable box', () => {
        const { container } = render(
            <DotRow
                className="text-sm"
                items={[
                    { key: 'a', node: <span>Потрібно 10 шт</span> },
                    { key: 'b', node: <span>На складі 4 шт</span> },
                ]}
            />,
        );
        const row = container.firstElementChild;
        expect(row).toHaveClass('dot-row', 'text-sm');
        const groups = container.querySelectorAll('.dot-row-group');
        expect(groups).toHaveLength(2);
        for (const group of groups) {
            const sep = group.firstElementChild;
            expect(sep).toHaveClass('dot-row-sep');
            expect(sep).toHaveAttribute('aria-hidden', 'true');
            expect(sep).toHaveTextContent('·');
        }
        expect(screen.getByText('На складі 4 шт').parentElement).toBe(groups[1]);
    });

    it('draws nothing but the row for an empty list', () => {
        const { container } = render(<DotRow items={[]} />);
        expect(container.querySelectorAll('.dot-row-group')).toHaveLength(0);
    });
});
