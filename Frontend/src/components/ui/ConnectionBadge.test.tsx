import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { ConnectionBadge } from './ConnectionBadge';

/**
 * «Р-27e», the owner 11.11.2026: the badge speaks only when something is
 * wrong. Live data says nothing at all.
 */
describe('ConnectionBadge', () => {
    it('renders nothing while the data is live', () => {
        const { container } = render(
            <ConnectionBadge isLive isError={false} updatedAt={Date.now()} />,
        );
        expect(container).toBeEmptyDOMElement();
        expect(screen.queryByText('Наживо')).not.toBeInTheDocument();
    });

    it('says «Немає зв’язку» when the link is lost', () => {
        render(<ConnectionBadge isLive={false} isError updatedAt={undefined} />);
        expect(screen.getByRole('status')).toHaveTextContent("Немає зв'язку");
    });

    it('says when the data was last fresh while it is stale', () => {
        const at = new Date(2026, 10, 11, 9, 5).getTime();
        render(<ConnectionBadge isLive={false} isError={false} updatedAt={at} />);
        expect(screen.getByRole('status')).toHaveTextContent('Оновлено 09:05');
    });
});
