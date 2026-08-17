import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { Badge, Button, Card, Input, Select, StatCard, Switch, TabPanel, Tabs } from './index';
import { expectNoA11yViolations } from '@/test/a11y';

describe('Input', () => {
    it('shows the error text, not just a red border', () => {
        // The error prop was accepted and coloured the border, but the text was rendered
        // NOWHERE: the user saw a red field with no hint at all about what
        // was wrong.
        render(<Input label="Прізвище" error="Вкажіть прізвище та ім’я" />);
        expect(screen.getByText('Вкажіть прізвище та ім’я')).toBeInTheDocument();
    });

    it('ties the error to the field for a screen reader', () => {
        render(<Input label="Прізвище" error="Вкажіть прізвище та ім’я" />);

        const field = screen.getByLabelText('Прізвище');
        expect(field).toHaveAttribute('aria-invalid', 'true');
        expect(field).toHaveAccessibleDescription('Вкажіть прізвище та ім’я');
    });

    it('the hint shows when there is no error', () => {
        render(<Input label="Телефон" hint="Формат: +380…" />);
        expect(screen.getByLabelText('Телефон')).toHaveAccessibleDescription('Формат: +380…');
    });

    it('an error replaces the hint rather than joining it', () => {
        render(<Input label="Телефон" hint="Формат: +380…" error="Невірний номер" />);
        expect(screen.queryByText('Формат: +380…')).not.toBeInTheDocument();
    });

    it('the label is associated with the field', () => {
        render(<Input label="Прізвище" />);
        expect(screen.getByLabelText('Прізвище')).toBeInTheDocument();
    });

    it('has no accessibility violations', async () => {
        const { container } = render(<Input label="Прізвище" error="Помилка" />);
        await expectNoA11yViolations(container);
    });
});

describe('Button', () => {
    it('does not suppress the focus indicator', () => {
        // The primitive carried focus:outline-none focus:ring-0 -- the button
        // removed the only sign of where the keyboard was, by itself.
        const { container } = render(<Button>Зберегти</Button>);
        const cls = container.querySelector('button')!.className;

        expect(cls).not.toContain('focus:outline-none');
        expect(cls).not.toContain('focus:ring-0');
    });

    it('ignores clicks while loading', async () => {
        const onClick = vi.fn();
        render(
            <Button isLoading onClick={onClick}>
                Зберегти
            </Button>,
        );

        await userEvent.setup().click(screen.getByRole('button'));
        expect(onClick).not.toHaveBeenCalled();
    });

    it('activates from the keyboard', async () => {
        const onClick = vi.fn();
        render(<Button onClick={onClick}>Зберегти</Button>);

        const user = userEvent.setup();
        await user.tab();
        await user.keyboard('{Enter}');

        expect(onClick).toHaveBeenCalled();
    });
});

describe('Select', () => {
    it('the label is associated with the select', () => {
        render(<Select label="Посада" options={[{ value: 'a', label: 'Паяльщик' }]} />);
        expect(screen.getByLabelText('Посада')).toBeInTheDocument();
    });

    it('has no accessibility violations', async () => {
        const { container } = render(
            <Select label="Посада" options={[{ value: 'a', label: 'Паяльщик' }]} />,
        );
        await expectNoA11yViolations(container);
    });
});

describe('Switch', () => {
    it('it is a real checkbox, so it works from the keyboard', async () => {
        function Harness() {
            const [on, setOn] = useState(false);
            return <Switch checked={on} onChange={setOn} label="Стелс-режим" />;
        }
        render(<Harness />);

        const user = userEvent.setup();
        await user.tab();
        await user.keyboard(' ');

        expect(screen.getByRole('switch')).toBeChecked();
    });

    it('has an accessible name', () => {
        render(<Switch checked={false} onChange={() => {}} label="Стелс-режим" />);
        expect(screen.getByRole('switch')).toHaveAccessibleName(/Стелс-режим/);
    });
});

describe('Tabs', () => {
    const items = [
        { id: 'main', label: 'Головна' },
        { id: 'hr', label: 'HR' },
        { id: 'audit', label: 'Журнал' },
    ];

    /**
     * Tabs and TabPanel always come as a pair: a tab points at its panel through
     * aria-controls, and with no panel that reference goes nowhere -- axe rightly
     * calls it a critical violation. That is exactly how they are wired now
     * in the management panel.
     */
    function Harness() {
        const [active, setActive] = useState('main');
        return (
            <>
                <Tabs tabs={items} active={active} onChange={setActive} />
                {items.map((t) => (
                    <TabPanel key={t.id} id={t.id} active={active}>
                        Вміст: {t.label}
                    </TabPanel>
                ))}
            </>
        );
    }

    it('only the active tab is reachable with Tab', () => {
        render(<Harness />);
        const tabs = screen.getAllByRole('tab');

        expect(tabs[0]).toHaveAttribute('tabindex', '0');
        expect(tabs[1]).toHaveAttribute('tabindex', '-1');
    });

    it('the right arrow moves to the next tab', async () => {
        render(<Harness />);
        const user = userEvent.setup();

        await user.tab();
        await user.keyboard('{ArrowRight}');

        expect(screen.getByRole('tab', { name: 'HR' })).toHaveAttribute('aria-selected', 'true');
    });

    it('End moves to the last tab', async () => {
        render(<Harness />);
        const user = userEvent.setup();

        await user.tab();
        await user.keyboard('{End}');

        expect(screen.getByRole('tab', { name: 'Журнал' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
    });

    it('has no accessibility violations', async () => {
        const { container } = render(<Harness />);
        await expectNoA11yViolations(container);
    });
});

describe('StatCard', () => {
    it('stays a plain figure when there is nothing to open', () => {
        const { container } = render(<StatCard label="Друк сьогодні" value={42} />);
        expect(container.querySelector('button')).toBeNull();
    });

    it('becomes a real button when it filters something', async () => {
        // A <div onClick> is unreachable by Tab and silent to a screen reader,
        // which is how «На зміні» ended up being a number nobody could open.
        const onClick = vi.fn();
        const user = userEvent.setup();
        render(
            <StatCard
                label="На зміні"
                value={7}
                onClick={onClick}
                ariaLabel="Показати присутніх у списку персоналу"
            />,
        );

        const card = screen.getByRole('button', { name: 'Показати присутніх у списку персоналу' });
        await user.click(card);
        expect(onClick).toHaveBeenCalledOnce();
    });

    it('is reachable from the keyboard', async () => {
        const onClick = vi.fn();
        const user = userEvent.setup();
        render(<StatCard label="Відсутні" value={2} onClick={onClick} ariaLabel="Відсутні" />);

        await user.tab();
        await user.keyboard('{Enter}');
        expect(onClick).toHaveBeenCalledOnce();
    });

    it('does not suppress the focus indicator', () => {
        const { container } = render(<StatCard label="Відсутні" value={2} onClick={() => {}} />);
        const cls = container.querySelector('button')!.className;
        expect(cls).toContain('focus-visible:outline');
    });

    it('has no accessibility violations either way', async () => {
        const plain = render(<StatCard label="Друк сьогодні" value={42} hint="шт." />);
        await expectNoA11yViolations(plain.container);
        plain.unmount();

        const pressable = render(
            <StatCard
                label="На зміні"
                value={7}
                onClick={() => {}}
                ariaLabel="Показати присутніх"
            />,
        );
        await expectNoA11yViolations(pressable.container);
    });
});

describe('Badge and Card', () => {
    it('Badge has no accessibility violations', async () => {
        const { container } = render(<Badge tone="danger">Прогул</Badge>);
        await expectNoA11yViolations(container);
    });

    it('Card has no accessibility violations', async () => {
        const { container } = render(
            <Card padding="md">
                <p>Вміст</p>
            </Card>,
        );
        await expectNoA11yViolations(container);
    });
});
