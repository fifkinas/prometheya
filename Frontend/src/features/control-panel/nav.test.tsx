import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import Sidebar from '@/components/layout/Sidebar';
import { NAV } from './nav';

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
