import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { useForemanStore, type ShiftModalConfig } from '@/store/useForemanStore';
import type { AttendanceRecord } from '@/TabletApp/components/tabs/AttendanceTab';
import type { WorkerInfo } from '@/types';
import ForemanDashboard from './ForemanDashboard';

// The dashboard's data plumbing is not under test — only the header's
// permission-gated Control Panel button and the action bar are.
let shiftStatus = 'draft';
// The two the submit lock reads: who is looking at the panel, and whether
// today's roster holds a row for them. `me` is null for an ordinary foreman —
// he is in nobody's list, his own included.
let me: WorkerInfo | null = null;
let attendance: Record<number, AttendanceRecord> = {};
vi.mock('@/TabletApp/components/useForemanDashboard', () => ({
    useForemanDashboard: () => ({
        state: { shiftStatus, attendance, currentShiftId: 1 },
        actions: {},
        computed: { me, filteredWorkers: [], availableSpecs: [] },
    }),
}));
vi.mock('@/TabletApp/components/tabs/AttendanceTab', () => ({ default: () => null }));
vi.mock('@/TabletApp/components/tabs/WorkLogsTab', () => ({ default: () => null }));
vi.mock('@/features/staff/PrintPanel', () => ({ default: () => null }));
vi.mock('@/features/staff/RegisterWorkerPanel', () => ({ default: () => null }));
// Captured rather than rendered: what the action bar decides to put on screen
// is the thing under test, and the modal itself is covered by its own file.
let lastModal: ShiftModalConfig | null = null;
vi.mock('@/TabletApp/components/modals/ConfirmModal', () => ({
    default: ({ modalConfig }: { modalConfig: ShiftModalConfig }) => {
        lastModal = modalConfig;
        return null;
    },
}));
vi.mock('@/TabletApp/components/modals/AbsenceModal', () => ({ default: () => null }));

const SENIOR: WorkerInfo = {
    id: 7,
    unique_code: 'F1',
    full_name: 'Ткаченко Олег',
    system_role: 'senior',
    specialization: 'senior_welder',
    is_hidden: false,
};

const MARKED: AttendanceRecord = {
    isPresent: true,
    hours: 8,
    minutes: 0,
    absence_reason: null,
    comment: null,
    lockedAt: null,
};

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
    me = null;
    attendance = {};
    lastModal = null;
    // The modal's state lives in a persisted zustand store, so it outlives the
    // render that opened it and would leak into the next test.
    useForemanStore.getState().setModalConfig({ show: false, type: null });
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

describe('the submit lock on the tablet holder’s own day', () => {
    it('refuses the submit while the holder has no attendance row of their own', () => {
        me = SENIOR;
        renderDashboard([]);

        fireEvent.click(screen.getByRole('button', { name: /Зберегти зміну/ }));

        expect(lastModal).toEqual({ show: true, type: 'self-unmarked' });
    });

    it('asks the ordinary question once that day has an answer', () => {
        me = SENIOR;
        attendance = { [SENIOR.id]: MARKED };
        renderDashboard([]);

        fireEvent.click(screen.getByRole('button', { name: /Зберегти зміну/ }));

        expect(lastModal).toEqual({ show: true, type: 'initial' });
    });

    it('leaves an ordinary foreman alone — he is in no roster, his own included', () => {
        // `me` stays null: «Може відмічати себе» is off for every foreman in
        // the plant today, and his presence is written by the submit itself.
        renderDashboard([]);

        fireEvent.click(screen.getByRole('button', { name: /Зберегти зміну/ }));

        expect(lastModal).toEqual({ show: true, type: 'initial' });
    });
});
