import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import PermissionMatrix, { type PermissionMatrixRow } from './PermissionMatrix';

/**
 * The matrix is deliberately presentational: three screens share it — a
 * bundle, a post, a person — and each brings its own rules baked into the
 * rows. What is tested here is the part they all lean on: the search over a
 * list that only grows («в досье огромнейший список прав, поиск, галочки» —
 * the owner, 29.08.2026), and the grey rows that say their reason instead of
 * meeting the click with a 403.
 */
describe('PermissionMatrix', () => {
    const rows: PermissionMatrixRow[] = [
        { code: 'print_labels', label: 'Друкує етикетки', checked: true, disabled: false },
        {
            code: 'access_control_panel',
            label: 'Доступ до панелі керування',
            checked: false,
            disabled: false,
        },
        {
            code: 'manage_system',
            label: 'Керує системою',
            checked: false,
            disabled: true,
            description: 'Цього права немає у вас',
        },
    ];

    /**
     * The same three rows grown past the search threshold with filler rights
     * whose labels and codes match none of the queries below. Since
     * 11.09.2026 the box only appears over a list longer than 24 rows.
     */
    const withFillers = (total: number): PermissionMatrixRow[] => [
        ...rows,
        ...Array.from({ length: total - rows.length }, (_, i) => ({
            code: `filler_${i}`,
            label: `Додаткове право ${i + 1}`,
            checked: false,
            disabled: false,
        })),
    ];
    const longList = withFillers(25);

    it('shows every row until the search narrows them by label', async () => {
        render(<PermissionMatrix rows={longList} onToggle={vi.fn()} />);

        expect(screen.getAllByRole('switch')).toHaveLength(25);

        // Case-insensitively: the person types the word as they say it.
        await userEvent.type(screen.getByLabelText('Пошук права'), 'ЕТИКЕТ');

        expect(screen.getAllByRole('switch')).toHaveLength(1);
        expect(screen.getByRole('switch', { name: /Друкує етикетки/ })).toBeInTheDocument();
    });

    it('matches the code too, for the developer standing at the screen', async () => {
        render(<PermissionMatrix rows={longList} onToggle={vi.fn()} />);

        await userEvent.type(screen.getByLabelText('Пошук права'), 'manage_sys');

        expect(screen.getAllByRole('switch')).toHaveLength(1);
        expect(screen.getByRole('switch', { name: /Керує системою/ })).toBeInTheDocument();
    });

    it('says plainly when nothing matches, quoting the query back', async () => {
        render(<PermissionMatrix rows={longList} onToggle={vi.fn()} />);

        await userEvent.type(screen.getByLabelText('Пошук права'), 'зарплата');

        expect(screen.queryAllByRole('switch')).toHaveLength(0);
        expect(screen.getByText('Жодне право не містить «зарплата»')).toBeInTheDocument();
    });

    it('draws no search box over a list of 24 rows, which fits on a screen', () => {
        render(<PermissionMatrix rows={withFillers(24)} onToggle={vi.fn()} />);

        expect(screen.queryByLabelText('Пошук права')).not.toBeInTheDocument();
        expect(screen.getAllByRole('switch')).toHaveLength(24);
    });

    it('draws the search box from the 25th row on', () => {
        render(<PermissionMatrix rows={withFillers(25)} onToggle={vi.fn()} />);

        expect(screen.getByLabelText('Пошук права')).toBeInTheDocument();
    });

    it('reports a toggle with the value the click asked for', async () => {
        const onToggle = vi.fn();
        render(<PermissionMatrix rows={rows} onToggle={onToggle} />);

        await userEvent.click(screen.getByRole('switch', { name: /Доступ до панелі керування/ }));
        expect(onToggle).toHaveBeenCalledWith('access_control_panel', true);

        await userEvent.click(screen.getByRole('switch', { name: /Друкує етикетки/ }));
        expect(onToggle).toHaveBeenCalledWith('print_labels', false);
    });

    it('a grey row says why, and a click on it reports nothing', async () => {
        const onToggle = vi.fn();
        render(<PermissionMatrix rows={rows} onToggle={onToggle} />);

        const locked = screen.getByRole('switch', { name: /Керує системою/ });
        expect(locked).toBeDisabled();
        expect(screen.getByText('Цього права немає у вас')).toBeInTheDocument();

        await userEvent.click(locked);
        expect(onToggle).not.toHaveBeenCalled();
    });

    it('wears the badge beside a personal deviation, inside the row it marks', () => {
        render(
            <PermissionMatrix
                rows={[
                    {
                        code: 'print_labels',
                        label: 'Друкує етикетки',
                        checked: true,
                        disabled: false,
                        badge: 'змінено вручну',
                    },
                ]}
                onToggle={vi.fn()}
            />,
        );

        // Part of the switch's own accessible name, not a floating chip: a
        // screen reader hears the deviation with the right it belongs to.
        expect(
            screen.getByRole('switch', { name: /Друкує етикетки.*змінено вручну/ }),
        ).toBeInTheDocument();
    });
});
