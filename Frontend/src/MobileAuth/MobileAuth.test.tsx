import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import MobileAuth from './MobileAuth';
import { useWorkerAuth } from '@/features/auth/hooks/useWorkerAuth.ts';
import { ToastProvider } from '@/components/ui';

vi.mock('@/features/auth/hooks/useWorkerAuth.ts', () => ({
    useWorkerAuth: vi.fn(),
}));

vi.mock('@/MobileAuth/hooks/useStats', () => ({
    useStats: () => ({ stats: null, fetchStats: vi.fn() }),
}));

vi.mock('@/MobileAuth/hooks/useMobilePrint', () => ({
    useMobilePrint: () => ({
        isPrintModalOpen: false,
        printStep: 'role',
        setPrintStep: vi.fn(),
        setPrintRole: vi.fn(),
        printAmount: 1,
        setPrintAmount: vi.fn(),
        printStartFrom: 1,
        setPrintStartFrom: vi.fn(),
        printResultMsg: '',
        executePrint: vi.fn(),
        resetAndClose: vi.fn(),
        setTargetWorkerCode: vi.fn(),
        setIsPrintModalOpen: vi.fn(),
    }),
}));

vi.mock('@/MobileAuth/components/AdminDashboard', () => ({
    AdminDashboard: () => <div>admin-dashboard-stub</div>,
}));

vi.mock('@/MobileAuth/components/Dashboard', () => ({
    Dashboard: () => <div>worker-dashboard-stub</div>,
}));

function renderWithAuth(auth: Partial<ReturnType<typeof useWorkerAuth>>) {
    vi.mocked(useWorkerAuth).mockReturnValue({
        status: 'success',
        message: '',
        workerNumber: '042',
        workerName: 'Тест Людина',
        role: 'worker',
        isSubmitting: false,
        login: vi.fn(),
        register: vi.fn(),
        ...auth,
    } as unknown as ReturnType<typeof useWorkerAuth>);

    return render(
        <ToastProvider>
            <MemoryRouter initialEntries={['/']}>
                <Routes>
                    <Route path="/" element={<MobileAuth />} />
                    <Route path="/control-panel" element={<div>control-panel-page</div>} />
                    <Route path="/hr-dashboard" element={<div>hr-dashboard-page</div>} />
                </Routes>
            </MemoryRouter>
        </ToastProvider>,
    );
}

function renderWithRole(role: string) {
    return renderWithAuth({ role });
}

describe('MobileAuth role routing', () => {
    it.each(['super_admin', 'director'])('sends %s to the control panel', (role) => {
        renderWithRole(role);
        expect(screen.getByText('control-panel-page')).toBeInTheDocument();
    });

    it('sends hr to the hr dashboard', () => {
        renderWithRole('hr');
        expect(screen.getByText('hr-dashboard-page')).toBeInTheDocument();
    });

    // The bug this file exists for: shift_supervisor used to fall through to
    // the plain worker dashboard with no way into the foreman panel.
    it.each(['sub_admin', 'shift_supervisor'])(
        'gives %s the admin view with the foreman panel button',
        (role) => {
            renderWithRole(role);
            expect(screen.getByText('admin-dashboard-stub')).toBeInTheDocument();
            expect(screen.getByText('Відкрити панель бригадира')).toBeInTheDocument();
        },
    );

    it('keeps a plain worker on the worker dashboard', () => {
        renderWithRole('worker');
        expect(screen.getByText('worker-dashboard-stub')).toBeInTheDocument();
        expect(screen.queryByText('Відкрити панель бригадира')).not.toBeInTheDocument();
    });

    // A senior signs in like management but works like a worker — no foreman
    // panel, no admin view, just the personal dashboard.
    it('keeps a senior on the worker dashboard', () => {
        renderWithRole('senior');
        expect(screen.getByText('worker-dashboard-stub')).toBeInTheDocument();
        expect(screen.queryByText('Відкрити панель бригадира')).not.toBeInTheDocument();
    });
});

describe('MobileAuth management login entry', () => {
    it('always offers the management login on the idle page', () => {
        renderWithAuth({ status: 'needs_interaction' });
        expect(screen.getByText('Вхід для керівництва')).toBeInTheDocument();
    });

    it('opens the password form on demand and comes back on «Скасувати»', async () => {
        const user = userEvent.setup();
        renderWithAuth({ status: 'needs_interaction' });

        await user.click(screen.getByText('Вхід для керівництва'));
        expect(screen.getByLabelText('Пароль або PIN-код')).toBeInTheDocument();
        expect(screen.getByLabelText('Табельний номер')).toBeInTheDocument();

        await user.click(screen.getByText('← Скасувати'));
        expect(screen.queryByLabelText('Пароль або PIN-код')).not.toBeInTheDocument();
        expect(screen.getByText('Вхід для керівництва')).toBeInTheDocument();
    });
});
