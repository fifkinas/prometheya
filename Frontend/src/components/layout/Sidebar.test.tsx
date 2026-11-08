import { render, screen } from '@testing-library/react';
import { Boxes, Users } from 'lucide-react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { expectNoA11yViolations } from '@/test/a11y';
import Sidebar from './Sidebar';
import type { NavItem } from './types';

const nav: NavItem[] = [
    { id: 'main', label: 'Огляд', icon: Boxes },
    { id: 'hr', label: 'Персонал', icon: Users, permission: 'MANAGE_STAFF' },
];

function renderSidebar(
    permissions: string[] = ['MANAGE_STAFF', 'submit_reports'],
    path = '/',
    isExternal = false,
) {
    return render(
        // useNavigate drives the panel links, so a router has to wrap it.
        <MemoryRouter initialEntries={[path]}>
            <Sidebar
                nav={nav}
                active="main"
                onSelect={vi.fn()}
                userName="Директор"
                roleLabel="Директор"
                onLogout={vi.fn()}
                permissions={permissions}
                isExternal={isExternal}
            />
        </MemoryRouter>,
    );
}

describe('Sidebar', () => {
    it('names every button even though the labels are hidden on the narrow rail', () => {
        renderSidebar();

        // Between 768 and 1023 the label span is display:none and the icon is
        // aria-hidden, so without aria-label these buttons announce as nothing.
        expect(screen.getByRole('button', { name: 'Огляд' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Персонал' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Панель бригадира' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Вийти' })).toBeInTheDocument();
    });

    it('offers a theme toggle outside the wide-rail block', () => {
        const { container } = renderSidebar();

        // Two toggles: one in the lg-only identity row, one in the lg:hidden
        // strip that the wall tablets are the only device to see. Drop the
        // second and those tablets lose theme switching entirely.
        const toggles = screen.getAllByRole('button', { name: /Перемкнути на .* тему/ });
        expect(toggles).toHaveLength(2);

        const narrowOnly = container.querySelector('.lg\\:hidden.flex.justify-center');
        expect(narrowOnly).not.toBeNull();
        expect(narrowOnly).toContainElement(toggles[1]!);
    });

    it('hides a section the session has no permission for', () => {
        renderSidebar([]);

        expect(screen.queryByRole('button', { name: 'Персонал' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Огляд' })).toBeInTheDocument();
    });

    it('hides the foreman panel from a session that may not submit reports', () => {
        // The one control in this rail that was drawn unconditionally while
        // every section above it went through the filter. An HR manager,
        // whose whole screen is supposed to be the attendance calendar, had a
        // «Панель бригадира» button sitting under it.
        renderSidebar(['MANAGE_STAFF']);

        expect(screen.queryByRole('button', { name: 'Панель бригадира' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Вийти' })).toBeInTheDocument();
    });

    // The panels used to be islands: the only cross-links were foreman →
    // control panel and shell → foreman, so «Програміст» — every right there
    // is — had no door from HR or the warehouse into the control panel
    // (owner, 28.08.2026).
    it('offers a door to every panel the session may open', () => {
        renderSidebar(['access_control_panel', 'view_all_logs', 'view_warehouse'], '/warehouse');

        // «Р-27», pass 3: the control panel and the HR page are one «Панель».
        expect(screen.getByRole('button', { name: 'Панель' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'HR-календар' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Кабінет працівника' })).toBeInTheDocument();
        // No right — no door; the server would refuse the screen anyway.
        expect(screen.queryByRole('button', { name: 'Панель бригадира' })).not.toBeInTheDocument();
    });

    // The order partner from Dnipro («У-1») is not on the plant's books, so
    // there is no worker's day behind «Кабінет працівника» for him.
    it('offers an outside partner no cabinet', () => {
        renderSidebar(['access_control_panel', 'manage_orders'], '/panel', true);

        expect(
            screen.queryByRole('button', { name: 'Кабінет працівника' }),
        ).not.toBeInTheDocument();
    });

    it('does not offer the screen the person is already standing on', () => {
        // Anywhere inside «Панель» is standing on it.
        renderSidebar(['access_control_panel', 'view_warehouse'], '/panel/warehouse/warehouse');

        expect(screen.queryByRole('button', { name: 'Панель' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Склад' })).toBeInTheDocument();
    });

    it('pins the rail to the viewport so the footer keeps the bottom corner', () => {
        // Without md:h-screen the rail is as tall as the page, and on a long
        // warehouse table «Вийти» ends up somewhere below the fold. The owner,
        // 21.08.2026: «сделай его закрепленным в левом нижнем углу».
        const { container } = renderSidebar();

        const aside = container.querySelector('aside')!;
        expect(aside.className).toContain('md:sticky');
        expect(aside.className).toContain('md:h-screen');
        // Without self-start the flex row stretches the rail to the page's
        // height, and a sticky element as tall as its container never moves.
        expect(aside.className).toContain('md:self-start');

        // The section list takes the overflow, not the page, or the footer
        // would be pushed out of a rail that can no longer grow.
        expect(container.querySelector('nav')!.className).toContain('overflow-y-auto');
        expect(screen.getByRole('button', { name: 'Вийти' }).parentElement!.className).toContain(
            'mt-auto',
        );
    });

    it('has no accessibility violations', async () => {
        const { container } = renderSidebar();
        await expectNoA11yViolations(container);
    });
});
