import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Boxes, Users } from 'lucide-react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { expectNoA11yViolations } from '@/test/a11y';
import TopBar from './TopBar';
import type { NavItem } from './types';

/**
 * Below 768 the sidebar is not rendered at all, so everything its footer
 * carried had to be rebuilt here. The owner, 21.08.2026, on the phone:
 * «в мобильной версии этого вообще нет» — no foreman panel, no name, no
 * theme switch, no way out.
 */

const nav: NavItem[] = [
    { id: 'main', label: 'Огляд', icon: Boxes },
    { id: 'hr', label: 'Персонал', icon: Users, permission: 'MANAGE_STAFF' },
];

function renderTopBar(props: Partial<Parameters<typeof TopBar>[0]> = {}) {
    // useNavigate drives the foreman-panel button, so a router has to wrap it.
    return render(
        <MemoryRouter>
            <TopBar
                title="Панель управління"
                nav={nav}
                active="main"
                onSelect={vi.fn()}
                permissions={['MANAGE_STAFF', 'submit_reports']}
                userName="Петренко Іван"
                roleLabel="Директор"
                onLogout={vi.fn()}
                {...props}
            />
        </MemoryRouter>,
    );
}

describe('TopBar', () => {
    it('carries the sidebar footer for a screen that has no sidebar', () => {
        renderTopBar();

        expect(screen.getByRole('button', { name: 'Панель бригадира' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Вийти' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Перемкнути на .* тему/ })).toBeInTheDocument();
    });

    it('says who is logged in and in what role', () => {
        renderTopBar();

        expect(screen.getByText(/Петренко Іван/)).toBeInTheDocument();
        expect(screen.getByText(/Директор/)).toBeInTheDocument();
    });

    it('hides the foreman panel from a session that may not submit reports', () => {
        // Same gate as the rail: an HR manager has no business on a screen
        // that submits a shift, and the server would refuse it anyway.
        renderTopBar({ permissions: ['MANAGE_STAFF'] });

        expect(screen.queryByRole('button', { name: 'Панель бригадира' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Вийти' })).toBeInTheDocument();
    });

    it('logs out through the handler it was given', async () => {
        const onLogout = vi.fn();
        const user = userEvent.setup();
        renderTopBar({ onLogout });

        await user.click(screen.getByRole('button', { name: 'Вийти' }));

        expect(onLogout).toHaveBeenCalledTimes(1);
    });

    it('draws no identity block when it was given no identity', () => {
        // The props are optional -- omitted, not passed as undefined, which
        // exactOptionalPropertyTypes refuses -- and a bar without them must
        // not render an empty name line or a «Вийти» that goes nowhere.
        render(
            <MemoryRouter>
                <TopBar title="Панель управління" permissions={['submit_reports']} />
            </MemoryRouter>,
        );

        expect(screen.queryByRole('button', { name: 'Вийти' })).not.toBeInTheDocument();
        expect(screen.queryByText('Петренко Іван')).not.toBeInTheDocument();
    });

    it('has no accessibility violations', async () => {
        // Tabs and their panel always come as a pair: every tab advertises
        // `aria-controls="panel-{id}"`, and a reference to nothing is a
        // critical violation. AppShell renders that panel around the section
        // content — this stands in for it.
        const { container } = render(
            <MemoryRouter>
                <TopBar
                    title="Панель управління"
                    nav={nav}
                    active="main"
                    onSelect={vi.fn()}
                    permissions={['MANAGE_STAFF', 'submit_reports']}
                    userName="Петренко Іван"
                    roleLabel="Директор"
                    onLogout={vi.fn()}
                />
                <div id="panel-main" role="tabpanel" aria-labelledby="tab-main" tabIndex={0}>
                    Огляд
                </div>
            </MemoryRouter>,
        );

        await expectNoA11yViolations(container);
    });
});
