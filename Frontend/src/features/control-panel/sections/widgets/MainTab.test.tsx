import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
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
vi.mock('@/features/control-panel/sections/widgets/SalaryRatesPanel', () => ({
    default: () => null,
}));
vi.mock('@/features/control-panel/sections/widgets/SpecializationsPanel', () => ({
    default: () => null,
}));
vi.mock('@/features/control-panel/sections/widgets/BroadcastPanel', () => ({
    default: () => null,
}));
vi.mock('@/features/control-panel/sections/widgets/PhasesChart', () => ({ default: () => null }));

vi.mock('@/api/admin.api', () => ({
    adminApi: {
        setWorkerElite: vi.fn(),
        updateWorkerRole: vi.fn(),
        updateWorkerProfile: vi.fn(),
    },
}));
vi.mock('@/api/director.api', () => ({
    directorApi: {
        getAttendanceHistory: vi.fn(),
        overrideDayAttendance: vi.fn(),
        resetWorkerAttendance: vi.fn(),
    },
}));
vi.mock('@/api/staff.api', () => ({ staffApi: { getSpecializations: vi.fn() } }));
vi.mock('@/api/foreman.api', () => ({ foremanApi: { deleteWorker: vi.fn() } }));

const FOREMAN = {
    id: 21,
    full_name: 'Бригадир Тестовий',
    unique_code: 'B-021',
    specialization: 'solderer',
    system_role: 'sub_admin',
    is_elite: false,
    is_hidden: false,
    is_hidden_from_status: false,
    hourly_rate: 0,
    rate_solder: 0,
    rate_weld: 0,
    rate_assemble: 0,
} as StaffMember;

const dataWith = (workers: StaffMember[]): DashboardData => ({
    liveShifts: [],
    analytics: null,
    liveAttendance: [],
    workers,
    phasesData: [],
    materials: [],
    specs: [],
});

function renderMainTab(data: DashboardData) {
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
            canGrantElite
            viewerRole="director"
            loadData={vi.fn()}
            attDate="2026-08-18"
            setAttDate={vi.fn()}
            showDrafts={false}
            setShowDrafts={vi.fn()}
            rateHigh={0}
            setRateHigh={vi.fn()}
            rateLow={0}
            setRateLow={vi.fn()}
        />
    );
    const view = render(element(data), { wrapper });
    /** A fresh dashboard payload, the way an invalidation delivers one. */
    return { update: (d: DashboardData) => view.rerender(element(d)) };
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(staffApi.getSpecializations).mockResolvedValue([]);
    vi.mocked(directorApi.getAttendanceHistory).mockResolvedValue([]);
    vi.mocked(adminApi.setWorkerElite).mockResolvedValue({ status: 'success' });
});

/**
 * «Кнопка доступу до панелі керування не рабочая вообще» — the owner, batch 10.
 *
 * The dossier's subject used to be `useState<StaffMember | null>`, filled with
 * the object the roster card was holding at the moment it was clicked, and
 * refreshed by nothing. Every field in the dossier was therefore as old as the
 * click; the elite switch is simply where it showed, because it is the one
 * control that re-reads the worker straight after writing to him. Granting
 * access succeeded on the server, the invalidation brought back a roster
 * saying so, and the switch flipped back to `false` under the director's
 * finger — from the frozen copy.
 */
describe('MainTab dossier subject', () => {
    it('follows the roster, not the snapshot from the click that opened it', async () => {
        const { update } = renderMainTab(dataWith([FOREMAN]));

        await userEvent.click(
            screen.getByRole('button', { name: `Відкрити досьє: ${FOREMAN.full_name}` }),
        );
        const eliteSwitch = () =>
            screen.getByRole('switch', { name: /Доступ до Панелі керування/ });
        expect(
            await screen.findByRole('switch', { name: /Доступ до Панелі керування/ }),
        ).not.toBeChecked();

        // Exactly what a refetch hands over: the same person, elite now, inside
        // a brand-new array. The old code kept showing the object it captured.
        update(dataWith([{ ...FOREMAN, is_elite: true }]));

        expect(eliteSwitch()).toBeChecked();
    });

    it('closes itself when the worker leaves the roster', async () => {
        const { update } = renderMainTab(dataWith([FOREMAN]));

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
