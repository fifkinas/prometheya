import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import PanelDock, { type DockSection } from './PanelDock';
import { openSections, tabPath, type PanelRights } from './sections';

/** The director's bundle as `role_registry.py` ships it: every section opens. */
const DIRECTOR: PanelRights = {
    permissions: [
        'access_control_panel',
        'view_all_logs',
        'view_production',
        'manage_production',
        'submit_reports',
        'print_labels',
        'register_workers',
        'archive_workers',
        'export_salary',
        'manage_posts',
        'manage_orders',
        'view_warehouse',
        'manage_system',
        'manage_printers',
        'manage_devices',
        'view_action_logs',
        'manage_accesses',
    ],
    allowed: null,
    rank: 6,
};

/** «Старший»: the door narrowed to «Виробництво», his shift and printing without it. */
const SENIOR: PanelRights = {
    permissions: [
        'print_labels',
        'print_trainee_labels',
        'view_own_logs',
        'submit_reports',
        'print_for_others',
        'access_control_panel',
        'view_production',
        'correct_production',
    ],
    allowed: ['production'],
    rank: 1,
};

/** The sections as `PanelApp` hands them to the dock: id, label, icon, first tab's address. */
function dockOf(rights: PanelRights, marks: Partial<Record<string, Partial<DockSection>>> = {}) {
    return openSections(rights).map((section): DockSection => ({
        id: section.id,
        label: section.label,
        icon: section.icon,
        to: tabPath(section.path, section.tabs[0]!.key),
        ...marks[section.id],
    }));
}

function renderDock(sections: DockSection[], active = '') {
    return render(
        <MemoryRouter>
            <PanelDock sections={sections} active={active} />
        </MemoryRouter>,
    );
}

const dock = () => screen.getByRole('navigation', { name: 'Розділи' });

describe('PanelDock — the phone dock is always sections («Р-27d» 3d-5)', () => {
    it('draws a full-rights person the first four sections and «Ще»', () => {
        renderDock(dockOf(DIRECTOR), 'sec-overview');

        const links = within(dock()).getAllByRole('link');
        expect(links.map((link) => link.textContent)).toEqual([
            'Огляд',
            'Зміна',
            'Люди',
            'Виробництво',
        ]);
        expect(links[0]).toHaveAttribute('aria-current', 'page');
        expect(links[1]).toHaveAttribute('href', '/panel/shift/hours');
        const more = within(dock()).getByRole('button', { name: 'Ще' });
        expect(more).toHaveAttribute('aria-expanded', 'false');
        expect(more).toHaveAttribute('aria-haspopup', 'dialog');
    });

    it('opens «Ще» on the other six, in three groups, and closes on a pick', async () => {
        const user = userEvent.setup();
        renderDock(dockOf(DIRECTOR), 'sec-overview');

        await user.click(within(dock()).getByRole('button', { name: 'Ще' }));

        const sheet = await screen.findByRole('dialog', { name: 'Ще' });
        const rest = within(sheet).getByRole('navigation', { name: 'Інші розділи' });
        expect(
            within(rest)
                .getAllByRole('link')
                .map((link) => link.textContent),
        ).toEqual(['Друк', 'Каталог', 'Якість', 'Склад', 'Система', 'Безпека']);
        // «Друк» · «Каталог, Якість, Склад» · «Система, Безпека», as the picture groups them.
        expect(rest.children).toHaveLength(3);
        expect(within(rest).getByRole('link', { name: 'Система' })).toHaveAttribute(
            'href',
            '/panel/system/state',
        );

        await user.click(within(rest).getByRole('link', { name: 'Безпека' }));
        expect(screen.queryByRole('dialog', { name: 'Ще' })).not.toBeInTheDocument();
    });

    it('lights «Ще» while the open section is one of its six', () => {
        renderDock(dockOf(DIRECTOR), 'sec-system');

        expect(within(dock()).getByRole('button', { name: 'Ще' })).toHaveAttribute(
            'aria-current',
            'page',
        );
        for (const link of within(dock()).getAllByRole('link')) {
            expect(link).not.toHaveAttribute('aria-current');
        }
    });

    it('carries a count from the sheet onto «Ще», so it is not hidden behind it', () => {
        renderDock(dockOf(DIRECTOR, { 'sec-security': { dot: true } }));

        expect(within(dock()).getByRole('button', { name: 'Ще: нове' })).toBeInTheDocument();
    });

    it('draws a senior his four sections and no «Ще»', () => {
        renderDock(dockOf(SENIOR), 'sec-shift');

        expect(
            within(dock())
                .getAllByRole('link')
                .map((link) => link.textContent),
        ).toEqual(['Зміна', 'Виробництво', 'Друк', 'Склад']);
        expect(within(dock()).queryByRole('button', { name: /Ще/ })).not.toBeInTheDocument();
    });

    it('draws three sections as three columns and no «Ще»', () => {
        renderDock(dockOf(SENIOR).slice(0, 3));

        expect(within(dock()).getAllByRole('link')).toHaveLength(3);
        expect(dock().className).toContain('grid-cols-3');
        expect(within(dock()).queryByRole('button')).not.toBeInTheDocument();
    });

    it('draws nothing on the door, where no section opens', () => {
        renderDock([]);

        expect(screen.queryByRole('navigation', { name: 'Розділи' })).not.toBeInTheDocument();
    });

    it('stands on the safe area, from one height token', () => {
        renderDock(dockOf(DIRECTOR));

        expect(dock().className).toContain(
            'h-[calc(var(--panel-dock-h)+env(safe-area-inset-bottom))]',
        );
        expect(dock().className).toContain('pb-[env(safe-area-inset-bottom)]');
        expect(dock().className).toContain('md:hidden');
    });
});
