import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';
import HRDashboardBody from './HRDashboardDirect';

/**
 * The HR manager's own screen, which was one section and a calendar — since
 * «Р-27» pass 3 the body of «Люди › Штат» in «Панель», the session the panel's.
 *
 * The owner, 20.08.2026: «доступ не только к HR-календарь, но и к штату».
 * Adding a person was already hers by right — the `hr` role carries
 * `register_workers` — so what was missing was a place to do it from.
 */

// Mutable, because half of what this screen does is decided by the bundle a
// director built rather than by the role code: «Посади» is there for a
// manage_posts holder and gone for everybody else, HR included.
const session = vi.hoisted(() => ({
    permissions: ['view_all_logs', 'register_workers', 'manage_posts'],
}));

vi.mock('@/features/auth/hooks/useManagementSession', () => ({
    useManagementSession: () => ({
        isLoading: false,
        isReady: true,
        workerId: '101',
        role: 'hr',
        permissions: session.permissions,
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
                    // /admin/leaderboard stopped sending these on 26.08.2026
                    // (audit M-6). The fixture keeps them anyway: this screen
                    // hangs on a wall in the shop, and the test below is about
                    // what it prints, not about what the server happens to send.
                    hourly_rate: 250,
                    rate_solder: 3,
                    rate_weld: 4,
                    rate_assemble: 5,
                    today_total: 0,
                    today_output: 0,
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
                    today_output: 0,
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
                    today_output: 0,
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
vi.mock('@/features/staff/ArchivedWorkersPanel', () => ({
    default: () => <div>Архів звільнених</div>,
}));
// Stubbed so the prop is readable: the panel itself is tested where it lives,
// and what matters here is that HR gets it WITHOUT the rights matrix.
vi.mock('@/features/control-panel/sections/widgets/SpecializationsPanel', () => ({
    default: ({ canEditBundles }: { canEditBundles?: boolean }) => (
        <div>Довідник посад: {String(canEditBundles)}</div>
    ),
}));
// The control panel's own «Оплати», stubbed for the same reason: the tab is
// tested where it lives, and what belongs here is that HR reaches it with the
// two rights read off her session and not off her role.
vi.mock('@/features/control-panel/sections/PaymentsTab', () => ({
    default: ({ canPay, canOverride }: { canPay?: boolean; canOverride?: boolean }) => (
        <div>
            Таблиця оплат: {String(canPay)}/{String(canOverride)}
        </div>
    ),
}));

// The control panel's two trial components, stubbed: they are tested where
// they live, and what belongs here is that HR's «Штат» mounts them (the «Э»
// review — she had no door to «Завершити стажування зараз»).
vi.mock('@/features/control-panel/sections/people/TraineePromotionsPanel', () => ({
    default: ({ workers }: { workers: unknown[] }) => (
        <div>Питання про стажування: {workers.length}</div>
    ),
    TraineeStagesPanel: ({ workers }: { workers: unknown[] }) => (
        <div>Стажування триває: {workers.length}</div>
    ),
}));

// The worker card is real here, not stubbed: what this file is about is
// whether the roster opens it on the right person and leaves the rest alone.
vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getWorkerContacts: vi.fn().mockResolvedValue({ phone: null, email: null }),
        updateWorkerProfile: vi.fn().mockResolvedValue({ status: 'success' }),
    },
}));
vi.mock('@/api/staff.api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/staff.api')>()),
    staffApi: {
        getSpecializations: vi.fn().mockResolvedValue({ posts: [] }),
        // Behind export_salary on the screen too, so it is asked for in the
        // tests below that hold the right — and nowhere else.
        getFinishedTrainees: vi.fn().mockResolvedValue([]),
    },
}));
// `useSpecLabels` reads the session answer itself rather than trusting a prop,
// so the mock above `useManagementSession` is not enough for it: this screen
// opens on `view_all_logs`, and the dictionary is behind `register_workers`.
vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn() } }));

function renderDashboard(withPayments = true) {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <MemoryRouter>
                        <HRDashboardBody
                            workerCode="101"
                            viewerRole="hr"
                            rank={null}
                            permissions={session.permissions}
                            mayEndTrial={false}
                            withPayments={withPayments}
                        />
                    </MemoryRouter>
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

describe('HRDashboardBody', () => {
    beforeEach(() => {
        // The call history too: one test below asserts that the dictionary was
        // never asked for, and it cannot see its own requests apart from the
        // ones the tests above it made.
        vi.clearAllMocks();
        session.permissions = ['view_all_logs', 'register_workers', 'manage_posts'];
        vi.mocked(foremanApi.checkSession).mockResolvedValue({
            status: 'success',
            permissions: session.permissions,
        });
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({ posts: [] });
    });

    it('opens on the calendar, as it always did', () => {
        renderDashboard();

        expect(screen.getByText('Календар явки')).toBeInTheDocument();
        expect(screen.queryByText('Форма реєстрації')).not.toBeInTheDocument();
    });

    it('gives the HR manager the form for adding people', async () => {
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));

        expect(screen.getByText('Форма реєстрації')).toBeInTheDocument();
        expect(screen.getByText('Пайщик Павло')).toBeInTheDocument();
        expect(screen.getByText('№ 102')).toBeInTheDocument();
    });

    // «Р-27d» 3d-3: out of «Список», onto «Стажування» — a tab of «Люди».
    it('puts the trial questions and the running stages on «Стажування»', async () => {
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));
        expect(screen.queryByText(/Питання про стажування/)).not.toBeInTheDocument();

        await user.click(screen.getByRole('tab', { name: 'Стажування' }));
        expect(screen.getByText('Питання про стажування: 3')).toBeInTheDocument();
        expect(screen.getByText('Стажування триває: 3')).toBeInTheDocument();
    });

    it('mounts neither trial panel without register_workers', async () => {
        session.permissions = ['view_all_logs'];
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));

        expect(screen.queryByRole('tab', { name: 'Стажування' })).not.toBeInTheDocument();
        expect(screen.queryByText(/Питання про стажування/)).not.toBeInTheDocument();
        expect(screen.queryByText(/Стажування триває/)).not.toBeInTheDocument();
    });

    /**
     * «Е5»: what HR types into «Довідник посад» is stored as an English slug,
     * and «Штат» prints the stored code under every name.
     */
    it('names a post from the dictionary in «Штат», and falls back without it', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'solderer', label: 'Мотальник' }],
        });
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));

        // Two people are stored as `solderer`, which the stub above renames.
        expect(await screen.findAllByText('Мотальник')).toHaveLength(2);
        expect(screen.queryByText('Паяльник')).not.toBeInTheDocument();
        // «Кадровик Катерина» is `hr` — a management job title with no
        // dictionary row of its own, so the shipped map still names her. Twice
        // on screen: her card, and the caption under her name in the sidebar.
        expect(screen.getAllByText('HR-Менеджер').length).toBeGreaterThan(0);
    });

    it('asks for no dictionary at all without register_workers', async () => {
        // The screen opens on `view_all_logs`, so a foreman can be standing in
        // front of it. Asking would spend a 403 on every load of the tab.
        const user = userEvent.setup();
        session.permissions = ['view_all_logs'];
        vi.mocked(foremanApi.checkSession).mockResolvedValue({
            status: 'success',
            permissions: ['view_all_logs'],
        });
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));

        expect(await screen.findAllByText('Паяльник')).toHaveLength(2);
        expect(screen.queryByText('Мотальник')).not.toBeInTheDocument();
        expect(staffApi.getSpecializations).not.toHaveBeenCalled();
    });

    it('never puts a pay rate on a screen that lives in the shop', async () => {
        // Belt and braces: the roster no longer carries rates at all, and a
        // row that somehow arrived with one still must not print it here —
        // the tablet is on a wall the whole floor walks past.
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));

        expect(screen.queryByText(/250/)).not.toBeInTheDocument();
        expect(screen.queryByText(/120/)).not.toBeInTheDocument();
    });

    it('shows a future hire with the day they start', async () => {
        // «Скрыт у бригадиров, виден у HR»: this list is the half where they
        // are visible, and the badge is what makes that useful rather than
        // confusing — the person is in the staff list and in nobody's crew.
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));

        expect(screen.getByText('Новенький Назар')).toBeInTheDocument();
        expect(screen.getByText('з 01.09')).toBeInTheDocument();
    });

    it('opens the worker card from the roster', async () => {
        // The list used to be inert, with a line under it telling the reader to
        // go and open the calendar instead -- a screen pointing at another
        // screen for the one thing it is about.
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));
        await user.click(screen.getByRole('button', { name: 'Картка працівника: Пайщик Павло' }));

        const card = within(await screen.findByRole('dialog'));
        expect(card.getByLabelText('Табельний номер')).toHaveValue('102');
    });

    it('hands the posts dictionary over without the rights matrix', async () => {
        // The owner, 21.08.2026: «когда бригадир добавит специальность hr».
        // canEditBundles={false} is the whole difference from the director's
        // copy: which permissions a post grants stays a MANAGE_SYSTEM question.
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Посади' }));

        expect(screen.getByText('Довідник посад: false')).toBeInTheDocument();
    });

    it('has no posts section for somebody without the right', () => {
        // A bundle a director builds decides this, so the section cannot be
        // bolted onto the role code the way the other two are.
        session.permissions = ['view_all_logs', 'register_workers'];
        renderDashboard();

        expect(screen.queryByRole('tab', { name: 'Посади' })).not.toBeInTheDocument();
    });

    it('gives «Оплати» to a holder of export_salary', async () => {
        // «Е9»: the same section the control panel has, on the screen HR
        // actually works from. One component, one set of routes behind it.
        session.permissions = ['view_all_logs', 'register_workers', 'export_salary'];
        const user = userEvent.setup();
        const { unmount } = renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Оплати' }));

        // canOverride is override_attendance, a separate right this bundle
        // does not carry: settling money and correcting a day are not the
        // same permission, and the tab must not assume they travel together.
        expect(screen.getByText('Таблиця оплат: true/false')).toBeInTheDocument();
        unmount();

        session.permissions = ['view_all_logs', 'export_salary', 'override_attendance'];
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Оплати' }));

        expect(screen.getByText('Таблиця оплат: true/true')).toBeInTheDocument();
    });

    it('draws no «Оплати» of its own when «Люди» has the item', () => {
        session.permissions = ['view_all_logs', 'register_workers', 'export_salary'];
        renderDashboard(false);

        expect(screen.queryByRole('tab', { name: 'Оплати' })).not.toBeInTheDocument();
    });

    it('has no «Оплати» section without export_salary', () => {
        // The screen opens on view_all_logs, so a foreman can be standing in
        // front of it — and pay is not his to read.
        session.permissions = ['view_all_logs', 'register_workers'];
        renderDashboard();

        expect(screen.queryByRole('tab', { name: 'Оплати' })).not.toBeInTheDocument();
        expect(screen.queryByText(/Таблиця оплат/)).not.toBeInTheDocument();
    });

    it('shows the archive under the staff list for a holder of archive_workers', async () => {
        // Batch «Г5»: «ця людина звільнилась» lands on HR's desk first, so the
        // right to archive came to her bundle — and the person she archives
        // has to be somewhere she can bring them back from.
        session.permissions = ['view_all_logs', 'register_workers', 'archive_workers'];
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));

        expect(screen.getByText('Архів звільнених')).toBeInTheDocument();
    });

    it('offers no archive section without the right', async () => {
        session.permissions = ['view_all_logs', 'register_workers'];
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));

        expect(screen.getByText('Форма реєстрації')).toBeInTheDocument();
        expect(screen.queryByText('Архів звільнених')).not.toBeInTheDocument();
    });

    it('puts «Архівувати» on the worker card exactly when the right is held', async () => {
        session.permissions = ['view_all_logs', 'register_workers', 'archive_workers'];
        const user = userEvent.setup();
        const { unmount } = renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));
        await user.click(screen.getByRole('button', { name: 'Картка працівника: Пайщик Павло' }));
        expect(
            within(await screen.findByRole('dialog')).getByRole('button', { name: /Архівувати/ }),
        ).toBeEnabled();
        unmount();

        session.permissions = ['view_all_logs', 'register_workers'];
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));
        await user.click(screen.getByRole('button', { name: 'Картка працівника: Пайщик Павло' }));
        expect(
            within(await screen.findByRole('dialog')).queryByRole('button', { name: /Архівувати/ }),
        ).not.toBeInTheDocument();
    });

    it('leaves a card the backend would refuse without a button', async () => {
        // The HR manager herself: equal rank, and _assert_can_manage answers
        // 403 to an equal. A button here would be the screen promising a right
        // she does not have.
        const user = userEvent.setup();
        renderDashboard();

        await user.click(screen.getByRole('tab', { name: 'Список' }));

        // Once on the screen: her card. The bar with her name is the panel's.
        expect(screen.getAllByText('Кадровик Катерина')).toHaveLength(1);
        expect(
            screen.queryByRole('button', { name: /Картка працівника: Кадровик Катерина/ }),
        ).not.toBeInTheDocument();
    });
});
