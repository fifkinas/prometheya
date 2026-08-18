import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import ForemanDashboard from './ForemanDashboard';

// The dashboard's data plumbing is not under test — only the header's
// permission-gated Control Panel button and the action bar are.
let shiftStatus = 'draft';
vi.mock('@/TabletApp/components/useForemanDashboard', () => ({
    useForemanDashboard: () => ({
        state: { shiftStatus, attendance: [], currentShiftId: 1 },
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
    // The dashboard now pulls useConfirm/useToast (the reopen flow) and a
    // React Query mutation, so the real providers wrap it — same pattern as
    // useManagementSession.test.tsx.
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <MemoryRouter>
                        <ForemanDashboard
                            foremanCode="F1"
                            permissions={permissions}
                            onLogout={() => {}}
                        />
                    </MemoryRouter>
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    shiftStatus = 'draft';
});

describe('ForemanDashboard', () => {
    it('shows the Control Panel button to an access_control_panel holder', () => {
        renderDashboard(['access_control_panel']);
        expect(screen.getByRole('button', { name: /Панель керування/ })).toBeInTheDocument();
    });

    it('hides the Control Panel button from everyone else', () => {
        renderDashboard([]);
        expect(screen.queryByText('Панель керування')).not.toBeInTheDocument();
    });

    it('has nothing to recall while the shift is a draft', () => {
        renderDashboard([]);
        expect(screen.queryByRole('button', { name: /Відкликати/ })).not.toBeInTheDocument();
    });

    it('lets the foreman recall his own exported shift', () => {
        // Owner decision: the only way back out of `exported` that is not an
        // UPDATE typed into the database by hand.
        shiftStatus = 'exported';
        renderDashboard([]);

        expect(screen.getByRole('button', { name: /Відкликати звіт/ })).toBeInTheDocument();
        expect(screen.getByText('Зміна: вивантажена')).toBeInTheDocument();
    });

    it('does not offer to re-close an exported shift', () => {
        // The server refuses it («повторне закриття неможливе»), so the button
        // could only ever produce an error toast — «Відкликати звіт» is the way
        // out, and it sits right next to this one.
        shiftStatus = 'exported';
        renderDashboard([]);

        expect(screen.getByRole('button', { name: /Перезаписати зміну/ })).toBeDisabled();
    });
});
