import { render, screen, within } from '@testing-library/react';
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

/** The rail's footer lives behind one button here; open it. */
async function openMenu(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole('button', { name: 'Меню' }));
    return within(screen.getByRole('menu', { name: 'Меню' }));
}

describe('TopBar', () => {
    it('carries the sidebar footer for a screen that has no sidebar', async () => {
        const user = userEvent.setup();
        renderTopBar();

        // Four bare icons beside the title came to 176px on a 390px phone and
        // pushed the title out of the bar entirely. Behind the one button they
        // are all still here, and with their names spelled out.
        const menu = await openMenu(user);
        expect(menu.getByRole('menuitem', { name: 'Панель бригадира' })).toBeInTheDocument();
        expect(menu.getByRole('menuitem', { name: 'Вийти' })).toBeInTheDocument();
        expect(menu.getByRole('button', { name: /Перемкнути на .* тему/ })).toBeInTheDocument();
    });

    it('closes the menu once something in it was chosen', async () => {
        const user = userEvent.setup();
        const onOpenProfile = vi.fn();
        renderTopBar({ onOpenProfile });

        const menu = await openMenu(user);
        await user.click(menu.getByRole('menuitem', { name: 'Мій профіль' }));

        expect(onOpenProfile).toHaveBeenCalledTimes(1);
        expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    });

    it('closes the menu on Escape without doing anything', async () => {
        const user = userEvent.setup();
        const onLogout = vi.fn();
        renderTopBar({ onLogout });

        await openMenu(user);
        await user.keyboard('{Escape}');

        expect(screen.queryByRole('menu')).not.toBeInTheDocument();
        expect(onLogout).not.toHaveBeenCalled();
    });

    it('says who is logged in and in what role', () => {
        renderTopBar();

        expect(screen.getByText(/Петренко Іван/)).toBeInTheDocument();
        expect(screen.getByText(/Директор/)).toBeInTheDocument();
    });

    it('hides the foreman panel from a session that may not submit reports', async () => {
        // Same gate as the rail: an HR manager has no business on a screen
        // that submits a shift, and the server would refuse it anyway.
        const user = userEvent.setup();
        renderTopBar({ permissions: ['MANAGE_STAFF'] });

        const menu = await openMenu(user);
        expect(menu.queryByRole('menuitem', { name: 'Панель бригадира' })).not.toBeInTheDocument();
        expect(menu.getByRole('menuitem', { name: 'Вийти' })).toBeInTheDocument();
    });

    it('carries the same panel doors the rail does, filtered the same way', async () => {
        // The phone has no rail, so the hamburger is where «Програміст» finds
        // the other panels — same registry, same permission filter.
        const user = userEvent.setup();
        renderTopBar({ permissions: ['access_control_panel', 'view_all_logs'] });

        const menu = await openMenu(user);
        expect(menu.getByRole('menuitem', { name: 'Панель' })).toBeInTheDocument();
        expect(menu.queryByRole('menuitem', { name: 'HR-календар' })).not.toBeInTheDocument();
        expect(menu.getByRole('menuitem', { name: 'Кабінет працівника' })).toBeInTheDocument();
        expect(menu.queryByRole('menuitem', { name: 'Склад' })).not.toBeInTheDocument();
    });

    it('logs out through the handler it was given', async () => {
        const onLogout = vi.fn();
        const user = userEvent.setup();
        renderTopBar({ onLogout });

        const menu = await openMenu(user);
        await user.click(menu.getByRole('menuitem', { name: 'Вийти' }));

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

        expect(screen.queryByRole('menuitem', { name: 'Вийти' })).not.toBeInTheDocument();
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

describe('TopBar menu motion («Р-27i» i-2)', () => {
    it('opens from its button: the corner under it is the origin, 120 ms', async () => {
        const user = userEvent.setup();
        renderTopBar();
        await openMenu(user);

        const menu = screen.getByRole('menu', { name: 'Меню' });
        expect(menu).toHaveClass('menu-in');
        expect(menu).toHaveClass('origin-top-right');
    });

    it('under reduced motion the first frame is the settled one', async () => {
        const original = window.matchMedia;
        window.matchMedia = (query: string) => {
            const list = original(query);
            Object.defineProperty(list, 'matches', {
                value: query.includes('prefers-reduced-motion'),
            });
            return list;
        };
        try {
            const user = userEvent.setup();
            renderTopBar();
            await openMenu(user);
            expect(screen.getByRole('menu', { name: 'Меню' })).not.toHaveClass('menu-in');
        } finally {
            window.matchMedia = original;
        }
    });
});
