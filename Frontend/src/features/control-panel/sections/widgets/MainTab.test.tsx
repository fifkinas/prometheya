import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import MainTab from './MainTab';
import { adminApi, type StaffMember } from '@/api/admin.api';
import { directorApi } from '@/api/director.api';
import { staffApi } from '@/api/staff.api';
import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';

/**
 * Everything on this screen except the roster and the dossier is stubbed out.
 * The panels below fetch their own data and paint charts; none of that is what
 * this file is about, and mounting them only buys flakiness.
 */
vi.mock('@/features/control-panel/sections/widgets/StatsRow', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/widgets/ExportPanel', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/widgets/LiveShiftsPanel', () => ({
    default: () => null,
}));
vi.mock('@/features/control-panel/sections/widgets/PrintMatrixPanel', () => ({
    default: () => null,
}));
vi.mock('@/features/control-panel/sections/widgets/SpecializationsPanel', () => ({
    default: () => null,
}));
vi.mock('@/features/control-panel/sections/widgets/PhasesChart', () => ({ default: () => null }));
// «Р-27», pass 3b: the two screens read their own data and have their own tests.
vi.mock('@/features/panel-overview/OverviewToday', () => ({
    default: ({ onOpenTimesheet }: { onOpenTimesheet: () => void }) => (
        <button type="button" onClick={onOpenTimesheet}>
            Табель
        </button>
    ),
}));
vi.mock('@/features/panel-overview/WhoSitsWhere', () => ({ default: () => null }));

vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getWorkerRights: vi.fn(),
        setWorkerPermission: vi.fn(),
        updateWorkerProfile: vi.fn(),
        getWorkerContacts: vi.fn(),
        // The dossier's table-PIN block, drawn for a reader with canEditContacts.
        getWorkerStationPin: vi.fn(),
        getWorkerBadge: vi.fn(),
        setWorkerStationPin: vi.fn(),
    },
}));
vi.mock('@/api/director.api', () => ({
    directorApi: {
        getAttendanceHistory: vi.fn(),
        overrideDayAttendance: vi.fn(),
        resetWorkerAttendance: vi.fn(),
    },
}));
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return { ...actual, staffApi: { getSpecializations: vi.fn() } };
});
vi.mock('@/api/foreman.api', () => ({ foremanApi: { archiveWorker: vi.fn() } }));

const FOREMAN = {
    id: 21,
    full_name: 'Бригадир Тестовий',
    unique_code: 'B-021',
    specialization: 'solderer',
    system_role: 'sub_admin',
    is_hidden: false,
    is_hidden_from_status: false,
} as StaffMember;

/** The rights payload as GET /admin/worker/{id}/permissions answers it. */
const FOREMAN_RIGHTS = {
    worker_id: 21,
    full_name: 'Бригадир Тестовий',
    role_label: 'Паяльщик',
    long_session: false,
    base: [],
    granted: [],
    revoked: [],
    effective: [],
    locked: [],
    editable: true,
    refusal: null,
    all_permissions: [{ code: 'access_control_panel', label: 'Доступ до панелі керування' }],
    viewer_permissions: ['access_control_panel'],
};

const dataWith = (workers: StaffMember[]): DashboardData => ({
    liveShifts: [],
    analytics: null,
    liveAttendance: [],
    workers,
    phasesData: [],
    materials: [],
    specs: [],
});

function renderMainTab(data: DashboardData, options: { canManagePosts?: boolean } = {}) {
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
    const element = (d: DashboardData) => (
        <MainTab
            data={d}
            live={false}
            canManageSystem
            canViewActionLogs
            canManagePosts={options.canManagePosts ?? true}
            canAssignRoles
            canOverrideAttendance
            canEditContacts
            canSeePay
            // Off: the production panel runs its own queries, and none of
            // them is what this file is about.
            canViewProduction={false}
            canManageProduction={false}
            canEraseLabels={false}
            canArchive
            viewerCode={null}
            viewerRole="super_admin"
            loadData={vi.fn()}
            attDate="2026-08-18"
            setAttDate={vi.fn()}
            showDrafts={false}
            setShowDrafts={vi.fn()}
        />
    );
    const view = render(element(data), { wrapper });
    /** A fresh dashboard payload, the way an invalidation delivers one. */
    return { update: (d: DashboardData) => view.rerender(element(d)) };
}

beforeEach(() => {
    vi.clearAllMocks();
    // The dossier remembers its tab in localStorage, so a test that left
    // «Права» open would otherwise decide what the next one renders.
    window.localStorage.clear();
    vi.mocked(staffApi.getSpecializations).mockResolvedValue({ posts: [] });
    vi.mocked(adminApi.getWorkerContacts).mockResolvedValue({ phone: null, email: null });
    vi.mocked(directorApi.getAttendanceHistory).mockResolvedValue([]);
    vi.mocked(adminApi.getWorkerRights).mockResolvedValue(FOREMAN_RIGHTS);
    vi.mocked(adminApi.getWorkerStationPin).mockResolvedValue({
        is_set: false,
        set_at: null,
        editable: true,
    });
    vi.mocked(adminApi.getWorkerBadge).mockResolvedValue({
        issued: false,
        issued_at: null,
        issued_by_name: null,
        editable: true,
    });
});

describe('the sections of «Огляд»', () => {
    it('lists them in the order the owner asked for, with the print matrix last', () => {
        renderMainTab(dataWith([]));

        expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
            'Огляд',
            'Хто де сидить',
            'Вивантаження й табель',
            'Виробництво',
            'Посади',
            'Друк',
        ]);
    });

    it('no longer carries the two sections that moved to other screens', () => {
        // «Ставки» is on «Оплати» beside the money it decides, «Оголошення» on
        // «Звук» beside the schedule. Leaving a copy here would mean two rate
        // editors writing to one setting.
        renderMainTab(dataWith([]));

        expect(screen.queryByRole('tab', { name: 'Ставки' })).not.toBeInTheDocument();
        expect(screen.queryByRole('tab', { name: 'Оголошення' })).not.toBeInTheDocument();
    });

    it('draws no «Посади» for a viewer the dictionary is refused to («Р-16»)', () => {
        renderMainTab(dataWith([]), { canManagePosts: false });

        expect(screen.queryByRole('tab', { name: 'Посади' })).not.toBeInTheDocument();
        expect(screen.getAllByRole('tab')).toHaveLength(5);
    });

    it('opens on the one-screen «Огляд», whose «Табель» leads to the roster', async () => {
        renderMainTab(dataWith([FOREMAN]));

        expect(screen.getByRole('tab', { name: 'Огляд' })).toHaveAttribute('aria-selected', 'true');
        // The roster and the date left «Огляд» for «Вивантаження й табель».
        expect(screen.queryByLabelText('Дані за день')).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Табель' }));

        expect(screen.getByRole('tab', { name: 'Вивантаження й табель' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
        expect(
            screen.getByRole('button', { name: `Відкрити досьє: ${FOREMAN.full_name}` }),
        ).toBeInTheDocument();
        expect(screen.getByLabelText('Дані за день')).toBeInTheDocument();
    });
});

/**
 * «Кнопка доступу до панелі керування не рабочая вообще» — the owner, batch 10.
 *
 * The panel-access control is the one that re-reads its subject immediately
 * after writing to it, so a stale subject showed there first: granting access
 * succeeded on the server and the switch flipped back to `false` under the
 * director's finger.
 *
 * Since D1 the grant is a personal checkbox in the rights matrix, settled on
 * the arrays the PUT itself answers with — the roster no longer carries the
 * flag at all. Same guarantee, so the same test: what the server confirmed
 * stays on screen, and the refetch that follows cannot undo it.
 */
describe('MainTab dossier subject', () => {
    it('keeps the access the server just granted, whatever the next refetch says', async () => {
        vi.mocked(adminApi.setWorkerPermission).mockResolvedValue({
            status: 'success',
            data: {
                changed: true,
                sessions_ended: 0,
                granted: ['access_control_panel'],
                revoked: [],
                effective: ['access_control_panel'],
            },
        });
        const { update } = renderMainTab(dataWith([FOREMAN]));

        await userEvent.click(screen.getByRole('tab', { name: 'Вивантаження й табель' }));
        await userEvent.click(
            screen.getByRole('button', { name: `Відкрити досьє: ${FOREMAN.full_name}` }),
        );
        // The matrix lives on the dossier's «Права» tab.
        await userEvent.click(await screen.findByRole('tab', { name: 'Права' }));
        const accessSwitch = () =>
            screen.getByRole('switch', { name: /Доступ до панелі керування/ });
        expect(
            await screen.findByRole('switch', { name: /Доступ до панелі керування/ }),
        ).not.toBeChecked();

        await userEvent.click(accessSwitch());

        await waitFor(() =>
            expect(adminApi.setWorkerPermission).toHaveBeenCalledWith(
                FOREMAN.id,
                'access_control_panel',
                true,
            ),
        );
        await waitFor(() => expect(accessSwitch()).toBeChecked());

        // The refetch the invalidation kicks off can easily be in flight while
        // the switch is being read, and land carrying the old value. That is
        // the exact shape of the snap-back, so it is the exact shape of the
        // test: a fresh roster array changes nothing — the matrix reads its
        // own payload, not the roster.
        update(dataWith([{ ...FOREMAN }]));

        expect(accessSwitch()).toBeChecked();
    });

    it('closes itself when the worker leaves the roster', async () => {
        const { update } = renderMainTab(dataWith([FOREMAN]));

        await userEvent.click(screen.getByRole('tab', { name: 'Вивантаження й табель' }));
        await userEvent.click(
            screen.getByRole('button', { name: `Відкрити досьє: ${FOREMAN.full_name}` }),
        );
        expect(await screen.findByText(/Досьє:/)).toBeInTheDocument();

        // Deletion is the real case: the dossier has nobody left to describe,
        // and holding the last known copy open would invite edits to a ghost.
        update(dataWith([]));

        expect(screen.queryByText(/Досьє:/)).not.toBeInTheDocument();
    });
});
