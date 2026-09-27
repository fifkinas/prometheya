import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import Sidebar from '@/components/layout/Sidebar';
import { NAV, sectionsFor } from './nav';

/**
 * «Система» («К-N13»): the panel's own gate is `access_control_panel`; the
 * section is `manage_system`'s. Rendered through the real sidebar and the real
 * NAV, so the test fails if either the entry or its permission goes missing.
 */
function renderNav(permissions: string[]) {
    return render(
        <MemoryRouter>
            <Sidebar
                nav={[...NAV]}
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
