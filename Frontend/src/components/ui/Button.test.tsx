import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { Button } from './Button';

/**
 * jsdom lays nothing out, so this pins the classes that decide the height: a
 * floor the label may outgrow, and `h-fit`, which keeps a button from being
 * stretched by a taller neighbour in its row («Р-27v»).
 */
describe('a button grows with a label that wraps', () => {
    it.each([
        ['sm', 'min-h-11'],
        ['md', 'min-h-11'],
        ['lg', 'min-h-14'],
        ['xl', 'min-h-[72px]'],
    ] as const)('size %s has a minimum height and no fixed one', (size, floor) => {
        render(<Button size={size}>Створити стіл і поставити сюди Tab 60 WiFi</Button>);

        const classes = screen.getByRole('button').className.split(/\s+/);
        expect(classes).toContain(floor);
        expect(classes).toContain('h-fit');
        expect(classes.filter((name) => /^(?:md:)?h-(?:\d|\[)/.test(name))).toEqual([]);
    });

    it('keeps the icon beside the label while it is busy', () => {
        render(
            <Button isLoading>
                <svg data-testid="icon" />
                Змінити фото
            </Button>,
        );

        // The icon's wrapper is a row, not an inline span: an svg is a block,
        // and inside an inline span it went above the words (15.12.2026).
        expect(screen.getByTestId('icon').parentElement).toHaveClass('inline-flex', 'items-center');
    });

    it('keeps the round icon button a fixed square', () => {
        render(<Button size="icon" aria-label="Закрити" />);

        expect(screen.getByRole('button', { name: 'Закрити' })).toHaveClass('h-11', 'w-11');
    });
});
