import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import HRDashboardDirect from './HRDashboardDirect';

/**
 * The HR manager's own screen, which was one section and a calendar.
 *
 * The owner, 20.08.2026: «доступ не только к HR-календарь, но и к штату».
 * Adding a person was already hers by right — the `hr` role carries
 * `register_workers` — so what was missing was a place to do it from.
 */

vi.mock('@/features/auth/hooks/useManagementSession', () => ({
    useManagementSession: () => ({
        isLoading: false,
        isReady: true,
        workerId: '101',
        role: 'hr',
        permissions: ['view_all_logs', 'register_workers'],
    }),
}));
vi.mock('@/features/auth/hooks/useLogout', () => ({ useLogout: () => () => undefined }));
vi.mock('@/features/control-panel/sections/useDirectorData', () => ({
    useDirectorData: () => ({
        data: {
            liveShifts: [],
            analytics: null,
            liveAttendance: [],
            workers: [
                {
                    id: 1,
                    unique_code: '101',
                    full_name: 'Кадровик Катерина',
                    specialization: 'hr',
                    system_role: 'hr',
                    is_hidden: false,
                    // Sent by /admin/leaderboard to everyone holding
                    // `view_all_logs`, and deliberately never rendered here.
                    hourly_rate: 250,
                    rate_solder: 3,
                    rate_weld: 4,
                    rate_assemble: 5,
                    today_total: 0,
                    spec_order: 1,
                },
                {
                    id: 2,
                    unique_code: '102',
                    full_name: 'Пайщик Павло',
                    specialization: 'solderer',
                    system_role: 'worker',
                    is_hidden: false,
                    hourly_rate: 120,
                    rate_solder: 2,
                    rate_weld: 2,
                    rate_assemble: 2,
                    today_total: 0,
                    spec_order: 2,
                },
                {
                    id: 3,
                    unique_code: '103',
                    full_name: 'Новенький Назар',
                    specialization: 'solderer',
                    system_role: 'worker',
                    is_hidden: false,
                    // Hired, entered, and not on the floor until September.
                    starts_on: '2026-09-01',
                    hourly_rate: 0,
                    rate_solder: 0,
                    rate_weld: 0,
                    rate_assemble: 0,
                    today_total: 0,
                    spec_order: 3,
                },
            ],
            phasesData: [],
            materials: [],
            specs: [],
        },
        isLoading: false,
        isError: false,
    }),
}));
vi.mock('@/features/control-panel/sections/HRTab', () => ({
    default: () => <div>Календар явки</div>,
}));
vi.mock('@/features/staff/RegisterWorkerPanel', () => ({
    default: () => <div>Форма реєстрації</div>,
}));

// The worker card is real here, not stubbed: what this file is about is
// whether the roster opens it on the right person and leaves the rest alone.
vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getWorkerContacts: vi.fn().mockResolvedValue({ phone: null, email: null }),
        updateWorkerProfile: vi.fn().mockResolvedValue({ status: 'success' }),
    },
}));
vi.mock('@/api/staff.api', () => ({
    staffApi: { getSpecializations: vi.fn().mockResolvedValue([]) },
}));

function renderDashboard() {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <MemoryRouter>
                    <HRDashboardDirect />
                </MemoryRouter>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

describe('HRDashboardDirect', () => {
    it('opens on the calendar, as it always did', () => {
        renderDashboard();

        expect(screen.getByText('Календар явки')).toBeInTheDocument();
        expect(screen.queryByText('Форма реєстрації')).not.toBeInTheDocument();
    });

    it('gives the HR manager the form for adding people', async () => {
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('button', { name: 'Штат' }));

        expect(screen.getByText('Форма реєстрації')).toBeInTheDocument();
        expect(screen.getByText('Пайщик Павло')).toBeInTheDocument();
        expect(screen.getByText('№ 102')).toBeInTheDocument();
    });

    it('never puts a pay rate on a screen that lives in the shop', async () => {
        // The rates arrive with the roster whether this screen wants them or
        // not: /admin/leaderboard sends them to every `view_all_logs` holder.
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('button', { name: 'Штат' }));

        expect(screen.queryByText(/250/)).not.toBeInTheDocument();
        expect(screen.queryByText(/120/)).not.toBeInTheDocument();
    });

    it('shows a future hire with the day they start', async () => {
        // «Скрыт у бригадиров, виден у HR»: this list is the half where they
        // are visible, and the badge is what makes that useful rather than
        // confusing — the person is in the staff list and in nobody's crew.
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('button', { name: 'Штат' }));

        expect(screen.getByText('Новенький Назар')).toBeInTheDocument();
        expect(screen.getByText('з 01.09')).toBeInTheDocument();
    });

    it('opens the worker card from the roster', async () => {
        // The list used to be inert, with a line under it telling the reader to
        // go and open the calendar instead -- a screen pointing at another
        // screen for the one thing it is about.
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('button', { name: 'Штат' }));
        await user.click(screen.getByRole('button', { name: 'Картка працівника: Пайщик Павло' }));

        const card = within(await screen.findByRole('dialog'));
        expect(card.getByLabelText('Табельний номер')).toHaveValue('102');
    });

    it('leaves a card the backend would refuse without a button', async () => {
        // The HR manager herself: equal rank, and _assert_can_manage answers
        // 403 to an equal. A button here would be the screen promising a right
        // she does not have.
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('button', { name: 'Штат' }));

        // Twice on the screen: her own name in the top bar, and her card.
        expect(screen.getAllByText('Кадровик Катерина')).toHaveLength(2);
        expect(
            screen.queryByRole('button', { name: /Картка працівника: Кадровик Катерина/ }),
        ).not.toBeInTheDocument();
    });
});
