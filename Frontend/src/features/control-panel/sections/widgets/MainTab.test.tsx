import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import MainTab, { type OverviewView } from './MainTab';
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
// Captures its props: what «Посади» is asked to fetch is decided here, by MainTab.
const specsPanel = vi.hoisted(() => vi.fn<(props: Record<string, unknown>) => null>(() => null));
vi.mock('@/features/control-panel/sections/widgets/SpecializationsPanel', () => ({
    default: specsPanel,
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
// «Схема»: the hall hands a tapped person to the one card (R4).
vi.mock('@/features/panel-overview/WhoSitsWhere', () => ({
    default: ({ onPersonClick }: { onPersonClick?: (workerId: number) => void }) => (
        <button type="button" onClick={() => onPersonClick?.(21)}>
            Людина на схемі
        </button>
    ),
}));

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

function renderMainTab(
    data: DashboardData,
    options: {
        canManagePosts?: boolean;
        canAssignRoles?: boolean;
        openPerson?: (workerId: number) => void;
        view?: OverviewView;
        onView?: (view: OverviewView) => void;
    } = {},
) {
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
            canAssignRoles={options.canAssignRoles ?? true}
            canOverrideAttendance
            // Off: the production panel runs its own queries, and none of
            // them is what this file is about.
            canViewProduction={false}
            canManageProduction={false}
            canEraseLabels={false}
            viewerCode={null}
            viewerRole="super_admin"
            attDate="2026-08-18"
            setAttDate={vi.fn()}
            showDrafts={false}
            setShowDrafts={vi.fn()}
            openPerson={options.openPerson}
            view={options.view}
            onView={options.onView}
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

    it('asks for the rights matrix under «Посади» only for an assign_roles reader', async () => {
        // The walk after deploy 421 (15.11.2026): a group leader with manage_posts
        // and no assign_roles got the server's refusal of GET /admin/roles drawn
        // as «Набори прав не завантажилися. Оновіть сторінку».
        renderMainTab(dataWith([]), { canAssignRoles: false });
        await userEvent.click(screen.getByRole('tab', { name: 'Посади' }));

        expect(specsPanel.mock.lastCall?.[0]).toMatchObject({ canEditBundles: false });
    });

    it('keeps the rights matrix under «Посади» for a reader who assigns rights', async () => {
        renderMainTab(dataWith([]), { canAssignRoles: true });
        await userEvent.click(screen.getByRole('tab', { name: 'Посади' }));

        expect(specsPanel.mock.lastCall?.[0]).toMatchObject({ canEditBundles: true });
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
 * P-105b, row «Люди» (13.11.2026): in the panel the counters and the roster
 * are «Люди › Явка»'s, and «Зміна › День» keeps the day's life alone.
 */
describe('the roster in the panel', () => {
    const rosterCard = () =>
        screen.queryByRole('button', { name: `Відкрити досьє: ${FOREMAN.full_name}` });

    it('leaves «День» without the roster', () => {
        renderMainTab(dataWith([FOREMAN]), { view: 'export', onView: vi.fn() });

        expect(screen.queryByRole('tab')).not.toBeInTheDocument();
        expect(rosterCard()).not.toBeInTheDocument();
    });

    it('draws the roster, under the date, on its own view and opens the one card', async () => {
        const openPerson = vi.fn();
        renderMainTab(dataWith([FOREMAN]), { view: 'roster', onView: vi.fn(), openPerson });

        expect(screen.getByLabelText('Дані за день')).toBeInTheDocument();
        const card = rosterCard();
        expect(card).toBeInTheDocument();
        if (card) await userEvent.click(card);
        expect(openPerson).toHaveBeenCalledWith(FOREMAN.id);
    });

    it('sends «Табель» of «Огляд» to the roster’s view', async () => {
        const onView = vi.fn();
        renderMainTab(dataWith([FOREMAN]), { view: 'today', onView });

        await userEvent.click(screen.getByRole('button', { name: 'Табель' }));
        expect(onView).toHaveBeenCalledWith('roster');
    });
});

/**
 * R4 («Р-27d» 3d-1): «Огляд» opens nobody in a dialog of its own any more. A
 * tap on a person — in «Табель» or on the hall — hands them to the panel's one
 * card; what the card does is `PersonPageBody.test.tsx`'s.
 */
describe('MainTab opens the one card', () => {
    it('from the roster of «Вивантаження й табель»', async () => {
        const openPerson = vi.fn();
        renderMainTab(dataWith([FOREMAN]), { openPerson });

        await userEvent.click(screen.getByRole('tab', { name: 'Вивантаження й табель' }));
        await userEvent.click(
            screen.getByRole('button', { name: `Відкрити досьє: ${FOREMAN.full_name}` }),
        );

        expect(openPerson).toHaveBeenCalledWith(FOREMAN.id);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('from «Хто де сидить»', async () => {
        const openPerson = vi.fn();
        renderMainTab(dataWith([FOREMAN]), { openPerson });

        await userEvent.click(screen.getByRole('tab', { name: 'Хто де сидить' }));
        await userEvent.click(screen.getByRole('button', { name: 'Людина на схемі' }));

        expect(openPerson).toHaveBeenCalledWith(21);
    });
});
