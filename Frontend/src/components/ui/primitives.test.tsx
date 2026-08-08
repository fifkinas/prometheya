import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { Badge, Button, Card, Input, Select, Switch, TabPanel, Tabs } from './index';
import { expectNoA11yViolations } from '@/test/a11y';

describe('Input', () => {
    it('показує текст помилки, а не тільки червону рамку', () => {
        // The error prop was accepted and coloured the border, but the text was rendered
        // NOWHERE: the user saw a red field with no hint at all about what
        // was wrong.
        render(<Input label="Прізвище" error="Вкажіть прізвище та ім’я" />);
        expect(screen.getByText('Вкажіть прізвище та ім’я')).toBeInTheDocument();
    });

    it('прив’язує помилку до поля для читалки', () => {
        render(<Input label="Прізвище" error="Вкажіть прізвище та ім’я" />);

        const field = screen.getByLabelText('Прізвище');
        expect(field).toHaveAttribute('aria-invalid', 'true');
        expect(field).toHaveAccessibleDescription('Вкажіть прізвище та ім’я');
    });

    it('підказка показується, коли помилки немає', () => {
        render(<Input label="Телефон" hint="Формат: +380…" />);
        expect(screen.getByLabelText('Телефон')).toHaveAccessibleDescription('Формат: +380…');
    });

    it('помилка витісняє підказку, а не додається до неї', () => {
        render(<Input label="Телефон" hint="Формат: +380…" error="Невірний номер" />);
        expect(screen.queryByText('Формат: +380…')).not.toBeInTheDocument();
    });

    it('label пов’язаний із полем', () => {
        render(<Input label="Прізвище" />);
        expect(screen.getByLabelText('Прізвище')).toBeInTheDocument();
    });

    it('не має порушень доступності', async () => {
        const { container } = render(<Input label="Прізвище" error="Помилка" />);
        await expectNoA11yViolations(container);
    });
});

describe('Button', () => {
    it('не гасить індикатор фокуса', () => {
        // The primitive carried focus:outline-none focus:ring-0 -- the button
        // removed the only sign of where the keyboard was, by itself.
        const { container } = render(<Button>Зберегти</Button>);
        const cls = container.querySelector('button')!.className;

        expect(cls).not.toContain('focus:outline-none');
        expect(cls).not.toContain('focus:ring-0');
    });

    it('під час завантаження не приймає натискань', async () => {
        const onClick = vi.fn();
        render(<Button isLoading onClick={onClick}>Зберегти</Button>);

        await userEvent.setup().click(screen.getByRole('button'));
        expect(onClick).not.toHaveBeenCalled();
    });

    it('спрацьовує з клавіатури', async () => {
        const onClick = vi.fn();
        render(<Button onClick={onClick}>Зберегти</Button>);

        const user = userEvent.setup();
        await user.tab();
        await user.keyboard('{Enter}');

        expect(onClick).toHaveBeenCalled();
    });
});

describe('Select', () => {
    it('label пов’язаний зі списком', () => {
        render(<Select label="Посада" options={[{ value: 'a', label: 'Пайщик' }]} />);
        expect(screen.getByLabelText('Посада')).toBeInTheDocument();
    });

    it('не має порушень доступності', async () => {
        const { container } = render(
            <Select label="Посада" options={[{ value: 'a', label: 'Пайщик' }]} />,
        );
        await expectNoA11yViolations(container);
    });
});

describe('Switch', () => {
    it('це справжній чекбокс — працює з клавіатури', async () => {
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

    it('має доступну назву', () => {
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

    it('лише активна вкладка бере фокус клавішею Tab', () => {
        render(<Harness />);
        const tabs = screen.getAllByRole('tab');

        expect(tabs[0]).toHaveAttribute('tabindex', '0');
        expect(tabs[1]).toHaveAttribute('tabindex', '-1');
    });

    it('стрілка вправо перемикає на наступну вкладку', async () => {
        render(<Harness />);
        const user = userEvent.setup();

        await user.tab();
        await user.keyboard('{ArrowRight}');

        expect(screen.getByRole('tab', { name: 'HR' })).toHaveAttribute('aria-selected', 'true');
    });

    it('End веде на останню вкладку', async () => {
        render(<Harness />);
        const user = userEvent.setup();

        await user.tab();
        await user.keyboard('{End}');

        expect(screen.getByRole('tab', { name: 'Журнал' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
    });

    it('не має порушень доступності', async () => {
        const { container } = render(<Harness />);
        await expectNoA11yViolations(container);
    });
});

describe('Badge і Card', () => {
    it('Badge не має порушень доступності', async () => {
        const { container } = render(<Badge tone="danger">Прогул</Badge>);
        await expectNoA11yViolations(container);
    });

    it('Card не має порушень доступності', async () => {
        const { container } = render(
            <Card padding="md">
                <p>Вміст</p>
            </Card>,
        );
        await expectNoA11yViolations(container);
    });
});
