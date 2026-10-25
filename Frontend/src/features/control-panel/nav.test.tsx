import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import Sidebar from '@/components/layout/Sidebar';
import type { NavItem } from '@/components/layout/types';
import { NAV, opensSection, sectionsFor } from './nav';

/**
 * «Система» («К-N13»): the panel's own gate is `access_control_panel`; the
 * section is `manage_system`'s. Rendered through the real sidebar and the real
 * NAV, so the test fails if either the entry or its permission goes missing.
 */
function renderNav(permissions: string[], rank?: number) {
    return render(
        <MemoryRouter>
            <Sidebar
                // The panel's own filter for what the sidebar cannot know:
                // the bundle list and the rank («И-6e»).
                nav={NAV.filter((item: NavItem) => opensSection(item, permissions, null, rank))}
                active="main"
                onSelect={vi.fn()}
                userName="Директор"
                roleLabel="Директор"
                onLogout={vi.fn()}
                permissions={permissions}
            />
        </MemoryRouter>,
    );
}

describe('sectionsFor', () => {
    it('names every section the rights open when the bundle is not narrowed', () => {
        expect(sectionsFor(['manage_printers', 'view_action_logs'])).toEqual([
            'Принтери',
            'Журнал',
        ]);
        expect(sectionsFor(['manage_printers', 'view_action_logs'], null)).toEqual([
            'Принтери',
            'Журнал',
        ]);
    });

    it('names the overlap of the rights and the bundle’s list, never more', () => {
        expect(
            sectionsFor(['view_all_logs', 'manage_printers'], ['main', 'printers', 'audit']),
        ).toEqual(['Огляд', 'Принтери']);
    });

    it('leaves «Розподіл» out without a rank and below 5, and lists it from 5', () => {
        const rights = ['view_all_logs'];
        expect(sectionsFor(rights)).not.toContain('Розподіл');
        expect(sectionsFor(rights, null, 4)).not.toContain('Розподіл');
        expect(sectionsFor(rights, null, 6)).toEqual([
            'Огляд',
            'Якість',
            'Батареї',
            'Люди',
            'Розподіл',
            'Прохідна',
            // «Ю»: rank 6 opens «Нововведення» as well.
            'Нововведення',
        ]);
        expect(sectionsFor(rights, null, 5)).not.toContain('Нововведення');
    });
});

describe('the «Прохідна» section («ХК-6»)', () => {
    it('needs rank 5 and view_all_logs, both', () => {
        expect(sectionsFor(['view_all_logs'], null, 4)).not.toContain('Прохідна');
        expect(sectionsFor(['access_control_panel'], null, 6)).not.toContain('Прохідна');
        expect(sectionsFor(['view_all_logs'], null, 5)).toContain('Прохідна');
    });
});

describe('the «Розподіл» section («И-6e»)', () => {
    it('is hidden at rank 4 whatever the rights', () => {
        renderNav(['access_control_panel', 'view_all_logs', 'manage_system'], 4);
        expect(screen.queryByRole('button', { name: 'Розподіл' })).not.toBeInTheDocument();
    });

    it('is shown at rank 5 without any right of its own', () => {
        renderNav(['access_control_panel'], 5);
        expect(screen.getByRole('button', { name: 'Розподіл' })).toBeInTheDocument();
    });
});

describe('the «Нововведення» section («Ю»)', () => {
    it('is hidden at rank 5 whatever the rights', () => {
        renderNav(['access_control_panel', 'view_all_logs', 'manage_system'], 5);
        expect(screen.queryByRole('button', { name: 'Нововведення' })).not.toBeInTheDocument();
    });

    it('is shown at rank 6 without any right of its own, right after «Система»', () => {
        renderNav(['access_control_panel', 'manage_system', 'manage_devices'], 6);
        expect(screen.getByRole('button', { name: 'Нововведення' })).toBeInTheDocument();
        const ids = NAV.map((item) => item.id);
        expect(ids.indexOf('changes')).toBe(ids.indexOf('system') + 1);
    });
});

describe('the «Журнал» section', () => {
    it('is offered to whoever holds view_action_logs, without manage_system', () => {
        renderNav(['access_control_panel', 'view_all_logs', 'view_action_logs']);
        expect(screen.getByRole('button', { name: 'Журнал' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Система' })).not.toBeInTheDocument();
    });

    it('is not offered on view_all_logs alone, which every foreman holds (audit L-1)', () => {
        renderNav(['access_control_panel', 'view_all_logs']);
        expect(screen.queryByRole('button', { name: 'Журнал' })).not.toBeInTheDocument();
    });

    it('is no longer opened by manage_system alone', () => {
        renderNav(['access_control_panel', 'manage_system']);
        expect(screen.queryByRole('button', { name: 'Журнал' })).not.toBeInTheDocument();
    });
});

describe('the «Принтери» section', () => {
    it('is offered on manage_printers, without manage_system', () => {
        renderNav(['access_control_panel', 'manage_printers']);
        expect(screen.getByRole('button', { name: 'Принтери' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Система' })).not.toBeInTheDocument();
    });

    it('is no longer opened by manage_system alone', () => {
        renderNav(['access_control_panel', 'manage_system']);
        expect(screen.queryByRole('button', { name: 'Принтери' })).not.toBeInTheDocument();
    });
});

describe('the «Пристрої» section («С-3»)', () => {
    it('is offered on manage_devices', () => {
        renderNav(['access_control_panel', 'manage_devices']);
        expect(screen.getByRole('button', { name: 'Пристрої' })).toBeInTheDocument();
    });

    it('is not opened by manage_printers or manage_system, which a shift lead holds', () => {
        renderNav(['access_control_panel', 'manage_printers', 'manage_system']);
        expect(screen.queryByRole('button', { name: 'Пристрої' })).not.toBeInTheDocument();
    });
});

describe('the «Система» section', () => {
    it('is offered to whoever holds manage_system', () => {
        renderNav(['access_control_panel', 'manage_system']);
        expect(screen.getByRole('button', { name: 'Система' })).toBeInTheDocument();
    });

    it('is not offered to a panel user without it', () => {
        renderNav(['access_control_panel', 'view_all_logs']);
        expect(screen.queryByRole('button', { name: 'Система' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Огляд' })).toBeInTheDocument();
    });
});

describe('the «Виробництво» section («КЯ-4»)', () => {
    // «Старший»: the door, the floor's read and the corrections — his bundle
    // narrows the panel to this one section.
    const SENIOR = [
        'access_control_panel',
        'view_production',
        'correct_production',
        'print_labels',
    ];

    it('is the one section a senior opens', () => {
        expect(sectionsFor(SENIOR, ['production'], 1)).toEqual(['Виробництво']);
    });

    it('is not drawn twice for whoever reads the floor inside «Огляд»', () => {
        const rights = ['view_all_logs', 'view_production'];
        expect(sectionsFor(rights)).toContain('Огляд');
        expect(sectionsFor(rights)).not.toContain('Виробництво');
    });

    it('stays shut without the floor’s read', () => {
        expect(sectionsFor(['access_control_panel', 'correct_production'])).not.toContain(
            'Виробництво',
        );
    });
});
