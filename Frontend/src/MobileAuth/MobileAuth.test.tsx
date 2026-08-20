import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import MobileAuth from './MobileAuth';
import { useWorkerAuth } from '@/features/auth/hooks/useWorkerAuth.ts';
import { foremanApi } from '@/api/foreman.api';
import { ToastProvider } from '@/components/ui';

vi.mock('@/api/foreman.api', () => ({
    foremanApi: { checkSession: vi.fn() },
}));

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

/** What GET /foreman/check-session answers for whoever is on the phone. */
function withSession(permissions: string[] | null) {
    vi.mocked(foremanApi.checkSession).mockResolvedValue(
        permissions === null
            ? { status: 'error', detail: 'Недостатньо прав' }
            : {
                  status: 'success',
                  worker_id: '042',
                  full_name: 'Тест Людина',
                  role: 'senior',
                  permissions,
              },
    );
}

function renderWithAuth(auth: Partial<ReturnType<typeof useWorkerAuth>>) {
    vi.mocked(useWorkerAuth).mockReturnValue({
        status: 'success',
        message: '',
        workerNumber: '042',
        workerName: 'Тест Людина',
        role: 'worker',
        // The default is «a code was scanned»: without one the screen is the
        // instruction below, not the forms.
        hasQrSession: true,
        isSubmitting: false,
        canRetry: false,
        retryCheck: vi.fn(),
        login: vi.fn(),
        ...auth,
    } as unknown as ReturnType<typeof useWorkerAuth>);

    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });

    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <MemoryRouter initialEntries={['/']}>
                    <Routes>
                        <Route path="/" element={<MobileAuth />} />
                        <Route path="/control-panel" element={<div>control-panel-page</div>} />
                        <Route path="/hr-dashboard" element={<div>hr-dashboard-page</div>} />
                    </Routes>
                </MemoryRouter>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

function renderWithRole(role: string) {
    return renderWithAuth({ role });
}

describe('MobileAuth role routing', () => {
    beforeEach(() => {
        withSession(null);
    });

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

describe('«Етикетки для стажерів» on the phone', () => {
    // The right is data the director edits from «Системні ролі», so the button
    // may not be drawn from the role in the store — that copy of the rule is
    // exactly what once locked the director out of a panel built for them.
    it('appears for whoever the session says holds the right', async () => {
        withSession(['print_labels', 'print_trainee_labels']);
        renderWithRole('senior');

        await waitFor(() => expect(screen.getByText('Етикетки для стажерів')).toBeInTheDocument());
    });

    it('stays hidden for a worker whose session carries no such right', async () => {
        withSession(['print_labels']);
        renderWithRole('worker');

        await waitFor(() => expect(foremanApi.checkSession).toHaveBeenCalled());
        expect(screen.queryByText('Етикетки для стажерів')).not.toBeInTheDocument();
    });

    it('stays hidden when the session cannot be read at all', async () => {
        withSession(null);
        renderWithRole('worker');

        await waitFor(() => expect(foremanApi.checkSession).toHaveBeenCalled());
        expect(screen.queryByText('Етикетки для стажерів')).not.toBeInTheDocument();
    });

    it('opens the form in a dialog', async () => {
        const user = userEvent.setup();
        withSession(['print_trainee_labels']);
        renderWithRole('senior');

        await user.click(await screen.findByText('Етикетки для стажерів'));
        expect(await screen.findByRole('dialog')).toBeInTheDocument();
        expect(screen.getByText('Друкувати для стажера')).toBeInTheDocument();
    });
});

describe('MobileAuth management login entry', () => {
    beforeEach(() => {
        withSession(null);
    });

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

        await user.click(screen.getByText('Скасувати'));
        expect(screen.queryByLabelText('Пароль або PIN-код')).not.toBeInTheDocument();
        expect(screen.getByText('Вхід для керівництва')).toBeInTheDocument();
    });
});

describe('MobileAuth without a scanned QR code', () => {
    beforeEach(() => {
        withSession(null);
    });

    // The loop the shop reported: the home-screen icon opens `/` with no
    // `?session=`, so the forms could only ever answer «відскануйте QR-код».
    it('asks for a code instead of drawing forms that cannot succeed', () => {
        renderWithAuth({ status: 'needs_interaction', hasQrSession: false });

        expect(screen.getByText('Потрібен QR-код')).toBeInTheDocument();
        expect(screen.queryByLabelText('Номер телефону')).not.toBeInTheDocument();
    });

    it('keeps the management way in, which needs no code', () => {
        renderWithAuth({ status: 'needs_interaction', hasQrSession: false });

        expect(screen.getByText('Вхід для керівництва')).toBeInTheDocument();
    });

    it('draws the form once a code is in hand', () => {
        renderWithAuth({ status: 'needs_interaction', hasQrSession: true });

        expect(screen.queryByText('Потрібен QR-код')).not.toBeInTheDocument();
        expect(screen.getByLabelText('Номер телефону')).toBeInTheDocument();
    });
});

/**
 * A phone cannot create an account any more (owner's decision, 19.08.2026).
 * The form was the one caller that spent a QR code without signing anybody in,
 * and it was the half of this screen that answered «QR-код недійсний» after
 * /auth/check had already unlocked the tablet from a live cookie.
 */
describe('MobileAuth no longer registers anybody', () => {
    beforeEach(() => {
        withSession(null);
    });

    it('offers sign-in only, and says where a new hire is added', () => {
        renderWithAuth({ status: 'needs_interaction', hasQrSession: true });

        expect(screen.queryByText('Новий співробітник? Реєстрація')).not.toBeInTheDocument();
        expect(screen.getByText(/Зверніться до бригадира/)).toBeInTheDocument();
    });
});

describe('MobileAuth when the check itself fails', () => {
    beforeEach(() => {
        withSession(null);
    });

    // The screen used to blame the QR code for every failure of /auth/check —
    // the one route that cannot fail because of a QR code.
    it('names the connection, not the code, and retries in place', async () => {
        const user = userEvent.setup();
        const retryCheck = vi.fn();
        renderWithAuth({
            status: 'error',
            message: "Немає зв'язку із сервером. Перевірте Wi-Fi і спробуйте ще раз.",
            canRetry: true,
            retryCheck,
        });

        expect(screen.getByText(/Немає зв'язку із сервером/)).toBeInTheDocument();
        expect(screen.queryByText(/QR-код застарів/)).not.toBeInTheDocument();

        await user.click(screen.getByText('Спробувати ще раз'));
        // Not a reload of `/`: that would throw away the scanned `?session=`
        // and cost a fresh trip to the tablet once the network came back.
        expect(retryCheck).toHaveBeenCalled();
    });
});
