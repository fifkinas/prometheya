import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import PeopleTab from './PeopleTab';
import type { StaffMember } from '@/api/admin.api';
import { directorApi } from '@/api/director.api';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getAttendanceHistory: vi.fn(),
        getWorkerOutput: vi.fn(),
        getActionLogs: vi.fn(),
        overrideDayAttendance: vi.fn(),
        resetWorkerAttendance: vi.fn(),
    },
}));
vi.mock('@/api/admin.api', () => ({
    adminApi: {
        setWorkerElite: vi.fn(),
        updateWorkerRole: vi.fn(),
        updateWorkerProfile: vi.fn(),
        issueTempPassword: vi.fn(),
    },
}));
vi.mock('@/api/staff.api', () => ({
    staffApi: {
        getSpecializations: vi.fn(),
        getSpecializationDictionary: vi.fn(),
        getSystemRoles: vi.fn(),
    },
}));
vi.mock('@/api/foreman.api', () => ({ foremanApi: { deleteWorker: vi.fn() } }));
// The two folded panels run their own queries and are not what these tests are
// about; the fold keeps them unmounted anyway until somebody opens it.
vi.mock('@/features/staff/RegisterWorkerPanel', () => ({
    default: () => <div>Форма реєстрації</div>,
}));
vi.mock('@/features/staff/ArchivedWorkersPanel', () => ({
    default: () => <div>Архів працівників</div>,
}));

const person = (over: Partial<StaffMember>): StaffMember => ({
    id: 1,
    full_name: 'Іваненко Іван',
    unique_code: '014',
    specialization: 'solderer',
    system_role: 'worker',
    is_elite: false,
    is_hidden: false,
    today_total: 0,
    today_output: 0,
    spec_order: 50,
    ...over,
});

// Three people whose surnames sort differently from their payroll numbers, so
// a test that finds one by number is not accidentally finding it by position.
const WORKERS = [
    person({ id: 1, full_name: 'Яременко Юрій', unique_code: '003', spec_order: 50 }),
    person({ id: 2, full_name: 'Іваненко Іван', unique_code: '014', spec_order: 50 }),
    person({ id: 3, full_name: 'Петренко Петро', unique_code: '027', spec_order: 50 }),
];

function renderTab(over: { canGrantElite?: boolean; focusWorkerId?: number } = {}) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(
        <PeopleTab
            workers={WORKERS}
            liveAttendance={[]}
            canGrantElite={over.canGrantElite ?? false}
            canOverrideAttendance={false}
            canRegister
            canArchive
            viewerCode={null}
            viewerRole="director"
            attDate="2026-08-14"
            loadData={vi.fn()}
            {...(over.focusWorkerId === undefined ? {} : { focusWorkerId: over.focusWorkerId })}
        />,
        { wrapper },
    );
}

/** The list rows, in the order they are drawn. */
const listedNames = () =>
    screen
        .getAllByRole('button')
        .map((b) => b.textContent ?? '')
        .filter((t) => /\d{3}$/.test(t));

beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    vi.mocked(staffApi.getSpecializations).mockResolvedValue([]);
    vi.mocked(staffApi.getSpecializationDictionary).mockResolvedValue([]);
    vi.mocked(directorApi.getAttendanceHistory).mockResolvedValue([]);
    vi.mocked(directorApi.getWorkerOutput).mockResolvedValue([]);
    vi.mocked(directorApi.getActionLogs).mockResolvedValue([]);
});

describe('PeopleTab', () => {
    it('finds a person by part of their surname', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.type(screen.getByLabelText('Пошук працівника'), 'петр');

        expect(listedNames()).toHaveLength(1);
        expect(screen.getByText('Петренко Петро')).toBeInTheDocument();
        expect(screen.queryByText('Яременко Юрій')).not.toBeInTheDocument();
    });

    it('finds a person by their payroll number', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.type(screen.getByLabelText('Пошук працівника'), '014');

        expect(listedNames()).toHaveLength(1);
        expect(screen.getByText('Іваненко Іван')).toBeInTheDocument();
    });

    it('orders the list by surname within one post, with Ukrainian letters in place', () => {
        renderTab();

        // «І» before «П» before «Я» — the point of localeCompare(_, 'uk').
        // Sorted by code units, «Іваненко» lands after «Яременко».
        const order = listedNames().map((t) => t.slice(0, 3));
        expect(order).toEqual(['Іва', 'Пет', 'Яре']);
    });

    it('opens the person on the right, with a tab for each thing about them', async () => {
        const user = userEvent.setup();
        renderTab({ canGrantElite: true });

        await user.click(screen.getByText('Петренко Петро'));

        expect(screen.getByRole('heading', { name: 'Петренко Петро' })).toBeInTheDocument();
        const tablist = screen.getByRole('tablist');
        expect(
            within(tablist)
                .getAllByRole('tab')
                .map((t) => t.textContent),
        ).toEqual(['Дані', 'Явка', 'Виробіток', 'Права', 'Журнал']);
    });

    it('hides «Права» from a viewer who cannot hand rights out', async () => {
        const user = userEvent.setup();
        renderTab({ canGrantElite: false });

        await user.click(screen.getByText('Петренко Петро'));

        const tablist = screen.getByRole('tablist');
        expect(within(tablist).queryByRole('tab', { name: 'Права' })).not.toBeInTheDocument();
        expect(within(tablist).getByRole('tab', { name: 'Журнал' })).toBeInTheDocument();
    });

    it('shows the chosen person and not the previous one after switching', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click(screen.getByText('Петренко Петро'));
        expect(screen.getByRole('heading', { name: 'Петренко Петро' })).toBeInTheDocument();

        await user.click(screen.getByText('Яременко Юрій'));

        expect(screen.getByRole('heading', { name: 'Яременко Юрій' })).toBeInTheDocument();
        expect(screen.queryByRole('heading', { name: 'Петренко Петро' })).not.toBeInTheDocument();
    });

    it('opens the person the global search asked for, without a tap', () => {
        // C-13: the palette answers «де шукати» by going there. Landing on
        // «Оберіть людину» after picking a name out of the search would be
        // asking the question back.
        renderTab({ focusWorkerId: 3 });

        expect(screen.getByRole('heading', { name: 'Петренко Петро' })).toBeInTheDocument();
    });

    it('asks for a person before it shows one', () => {
        renderTab();

        expect(screen.getByText('Оберіть людину')).toBeInTheDocument();
        expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
    });
});
