import { render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import PermissionMatrix, {
    type PermissionMatrixGroup,
    type PermissionMatrixRow,
} from './PermissionMatrix';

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

/**
 * «Ч-2» (the owner, 15.10.2026: «сейчас всё вразброс»): the rows are drawn
 * under the heading that says what they open, in the server's order.
 */
describe('PermissionMatrix groups', () => {
    const groups: PermissionMatrixGroup[] = [
        { code: 'foreman_panel', label: 'Панель бригадира', description: 'Панель бригадира.' },
        {
            code: 'control_panel',
            label: 'Панель керування',
            description: 'Кожне право відкриває свій розділ.',
            notes: [{ label: 'Розподіл', description: 'Не перемикач: за посадою.' }],
        },
        { code: 'programmer', label: 'Лише програміст', description: 'Лише «Програміст».' },
    ];
    const grouped: PermissionMatrixRow[] = [
        // Out of order on purpose: the group decides where a row is drawn.
        {
            code: 'view_warehouse',
            label: 'Бачить склад',
            checked: false,
            disabled: false,
            group: 'control_panel',
        },
        {
            code: 'submit_reports',
            label: 'Здає звіти змін',
            checked: false,
            disabled: false,
            group: 'foreman_panel',
        },
        {
            code: 'delete_action_logs',
            label: 'Службовий ключ',
            checked: false,
            disabled: true,
            group: 'programmer',
            description: 'Це право тримає лише «Програміст»; іншим його не видають.',
        },
    ];
    const fillers = (total: number): PermissionMatrixRow[] =>
        Array.from({ length: total }, (_, i) => ({
            code: `filler_${i}`,
            label: `Додаткове право ${i + 1}`,
            checked: false,
            disabled: false,
            group: 'control_panel',
        }));

    it('draws the headings in order, each with what it opens and its rows', () => {
        render(<PermissionMatrix rows={grouped} groups={groups} onToggle={vi.fn()} />);

        expect(screen.getAllByRole('heading').map((h) => h.textContent)).toEqual([
            'Панель бригадира',
            'Панель керування',
            'Лише програміст',
        ]);
        const panel = screen.getByRole('region', { name: 'Панель керування' });
        expect(within(panel).getByText('Кожне право відкриває свій розділ.')).toBeInTheDocument();
        expect(within(panel).getByRole('switch', { name: /Бачить склад/ })).toBeInTheDocument();
        // An information row, not a switch.
        expect(within(panel).getByText('Розподіл')).toBeInTheDocument();
        expect(within(panel).getAllByRole('switch')).toHaveLength(1);
        const foreman = screen.getByRole('region', { name: 'Панель бригадира' });
        expect(
            within(foreman).getByRole('switch', { name: /Здає звіти змін/ }),
        ).toBeInTheDocument();
    });

    it('greys the programmer’s row with its reason', () => {
        render(<PermissionMatrix rows={grouped} groups={groups} onToggle={vi.fn()} />);

        expect(screen.getByRole('switch', { name: /Службовий ключ/ })).toBeDisabled();
        expect(screen.getByText(/тримає лише «Програміст»/)).toBeInTheDocument();
    });

    it('filters inside the groups and keeps the heading of every group with a match', async () => {
        render(
            <PermissionMatrix
                rows={[...grouped, ...fillers(23)]}
                groups={groups}
                onToggle={vi.fn()}
            />,
        );

        await userEvent.type(screen.getByLabelText('Пошук права'), 'склад');

        expect(screen.getAllByRole('switch')).toHaveLength(1);
        expect(screen.getByRole('heading', { name: 'Панель керування' })).toBeInTheDocument();
        expect(screen.queryByRole('heading', { name: 'Панель бригадира' })).toBeNull();
    });
});

/**
 * «Ч-3» (the owner: «если включил это, нужно включить ещё панель управления»):
 * a right that is on and cannot act says what it lacks, the moment it is
 * flipped, for as long as it is so — and the row it waits for is outlined.
 */
describe('PermissionMatrix hints', () => {
    const base: PermissionMatrixRow[] = [
        {
            code: 'access_control_panel',
            label: 'Відкриває панель керування',
            checked: false,
            disabled: false,
        },
        {
            code: 'view_all_logs',
            label: 'Бачить явку і виробіток усіх',
            checked: false,
            disabled: false,
            requires: ['access_control_panel'],
        },
        {
            code: 'view_warehouse',
            label: 'Бачить склад',
            checked: false,
            disabled: false,
            requires: ['access_control_panel'],
        },
        {
            code: 'view_action_logs',
            label: 'Читає журнал дій',
            checked: false,
            disabled: false,
            requires: ['access_control_panel', 'view_all_logs'],
            requiresPartial: { view_all_logs: 'вкладки «Журнал» у картці людини' },
        },
    ];

    /** The matrix over local state, the way a bundle editor holds it. */
    function Harness({ start = [] as string[] }) {
        const [on, setOn] = useState<string[]>(start);
        return (
            <PermissionMatrix
                rows={base.map((row) => ({ ...row, checked: on.includes(row.code) }))}
                onToggle={(code, next) =>
                    setOn((cur) => (next ? [...cur, code] : cur.filter((c) => c !== code)))
                }
            />
        );
    }
    const doorWanted = 'Увімкнено, але не діє: потрібно «Відкриває панель керування»';
    const row = (code: string) => screen.getByTestId(`permission-row-${code}`);

    it('says what the right lacks the moment it is flipped, and outlines the door', async () => {
        render(<Harness />);
        expect(screen.queryByText(doorWanted)).toBeNull();

        await userEvent.click(screen.getByRole('switch', { name: /Бачить склад/ }));

        expect(within(row('view_warehouse')).getByText(doorWanted)).toBeInTheDocument();
        expect(row('access_control_panel')).toHaveAttribute('data-outlined', 'true');
    });

    it('keeps saying it while the state is wrong', async () => {
        render(<Harness start={['view_warehouse']} />);

        expect(within(row('view_warehouse')).getByText(doorWanted)).toBeInTheDocument();
        await userEvent.click(screen.getByRole('switch', { name: /Бачить явку/ }));

        expect(within(row('view_warehouse')).getByText(doorWanted)).toBeInTheDocument();
        expect(within(row('view_all_logs')).getByText(doorWanted)).toBeInTheDocument();
    });

    it('goes when the requirement is met', async () => {
        render(<Harness start={['view_warehouse']} />);

        await userEvent.click(screen.getByRole('switch', { name: /Відкриває панель керування/ }));

        expect(screen.queryByText(doorWanted)).toBeNull();
        expect(row('access_control_panel')).not.toHaveAttribute('data-outlined');
    });

    it('goes when the right itself is turned off', async () => {
        render(<Harness start={['view_warehouse']} />);

        await userEvent.click(screen.getByRole('switch', { name: /Бачить склад/ }));

        expect(screen.queryByText(doorWanted)).toBeNull();
    });

    it('says once under the door what stops working when it is turned off', async () => {
        render(<Harness start={['access_control_panel', 'view_all_logs', 'view_warehouse']} />);
        expect(screen.queryByText(/Без панелі не діятимуть/)).toBeNull();

        await userEvent.click(screen.getByRole('switch', { name: /Відкриває панель керування/ }));

        expect(
            within(row('access_control_panel')).getByText(
                'Без панелі не діятимуть: Бачить явку і виробіток усіх, Бачить склад',
            ),
        ).toBeInTheDocument();
    });

    it('names the part a partial requirement holds back', () => {
        render(<Harness start={['access_control_panel', 'view_action_logs']} />);

        expect(
            within(row('view_action_logs')).getByText(
                'Діє не повністю: для вкладки «Журнал» у картці людини потрібно ще «Бачить явку і виробіток усіх»',
            ),
        ).toBeInTheDocument();
        expect(row('view_all_logs')).toHaveAttribute('data-outlined', 'true');
    });

    it('draws a condition under the switch whatever the state', () => {
        render(
            <PermissionMatrix
                rows={[
                    {
                        code: 'print_for_others',
                        label: 'Друкує етикетки за інших',
                        checked: false,
                        disabled: false,
                        condition: 'Діє лише на посаді, що веде ділянку.',
                    },
                ]}
                onToggle={vi.fn()}
            />,
        );

        expect(screen.getByText('Діє лише на посаді, що веде ділянку.')).toBeInTheDocument();
    });
});
