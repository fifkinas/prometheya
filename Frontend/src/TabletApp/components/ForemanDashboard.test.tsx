import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import ForemanDashboard from './ForemanDashboard';

// The dashboard's data plumbing is not under test — only the header's
// permission-gated Control Panel button is.
vi.mock('@/TabletApp/components/useForemanDashboard', () => ({
    useForemanDashboard: () => ({
        state: { shiftStatus: 'draft', attendance: [] },
        actions: {},
        computed: { filteredWorkers: [], availableSpecs: [] },
    }),
}));
vi.mock('@/TabletApp/components/tabs/AttendanceTab', () => ({ default: () => null }));
vi.mock('@/TabletApp/components/tabs/WorkLogsTab', () => ({ default: () => null }));
vi.mock('@/features/staff/PrintPanel', () => ({ default: () => null }));
vi.mock('@/features/staff/RegisterWorkerPanel', () => ({ default: () => null }));
vi.mock('@/TabletApp/components/modals/ConfirmModal', () => ({ default: () => null }));
vi.mock('@/TabletApp/components/modals/AbsenceModal', () => ({ default: () => null }));

function renderDashboard(permissions: string[]) {
    return render(
        <MemoryRouter>
            <ForemanDashboard foremanCode="F1" permissions={permissions} onLogout={() => {}} />
        </MemoryRouter>,
    );
}

describe('ForemanDashboard', () => {
    it('shows the Control Panel button to an access_control_panel holder', () => {
        renderDashboard(['access_control_panel']);
        expect(screen.getByRole('button', { name: /Панель керування/ })).toBeInTheDocument();
    });

    it('hides the Control Panel button from everyone else', () => {
        renderDashboard([]);
        expect(screen.queryByText('Панель керування')).not.toBeInTheDocument();
    });
});
