import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import WorkerDossierModal from './WorkerDossierModal';
import { directorApi } from '@/api/director.api';
import { staffApi } from '@/api/staff.api';
import type { StaffMember } from '@/api/admin.api';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getAttendanceHistory: vi.fn(),
        overrideDayAttendance: vi.fn(),
        resetWorkerAttendance: vi.fn(),
    },
}));
vi.mock('@/api/admin.api', () => ({
    adminApi: {
        setWorkerElite: vi.fn(),
        updateWorkerRole: vi.fn(),
        updateWorkerProfile: vi.fn(),
    },
}));
vi.mock('@/api/staff.api', () => ({
    staffApi: { getSpecializations: vi.fn() },
}));
vi.mock('@/api/foreman.api', () => ({
    foremanApi: { deleteWorker: vi.fn() },
}));

const worker: StaffMember = {
    id: 7,
    full_name: 'Тестовий Працівник',
    unique_code: 'W-007',
    specialization: 'solderer',
    system_role: 'worker',
    is_elite: false,
    is_hidden: false,
    is_hidden_from_status: false,
    hourly_rate: 0,
    rate_solder: 0,
    rate_weld: 0,
    rate_assemble: 0,
} as StaffMember;

/** One foreman's mark, so the correction form has something to seed from. */
const liveAttendance = [
    {
        worker_id: 7,
        worker_name: 'Тестовий Працівник',
        specialization: 'solderer',
        has_conflict: false,
        marks: [
            {
                att_id: 42,
                foreman: 'Бригадир Один',
                is_present: true,
                hours: 9,
                minutes: 0,
                live_hours: 9,
                live_minutes: 0,
                absence_reason: null,
            },
        ],
    },
];

function renderDossier(
    overrides: { worker?: StaffMember; canGrantElite?: boolean; viewerRole?: string } = {},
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
    return render(
        <WorkerDossierModal
            worker={overrides.worker ?? worker}
            canGrantElite={overrides.canGrantElite ?? false}
            viewerRole={overrides.viewerRole ?? 'director'}
            onClose={vi.fn()}
            loadData={vi.fn()}
            liveAttendance={liveAttendance}
            liveShifts={[]}
            attDate="2026-08-14"
        />,
        { wrapper },
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(staffApi.getSpecializations).mockResolvedValue([]);
    vi.mocked(directorApi.getAttendanceHistory).mockResolvedValue([]);
});

describe('WorkerDossierModal change log', () => {
    it('lists who rewrote the day, newest first, with the backend wording', async () => {
        vi.mocked(directorApi.getAttendanceHistory).mockResolvedValue([
            {
                id: 2,
                work_date: '2026-08-14',
                actor_name: 'Директор Історії',
                action: 'override_all',
                details: 'перезаписав явку всіх бригадирів: відсутній (Прогул)',
                created_at: '2026-08-14T14:30:00+03:00',
            },
            {
                id: 1,
                work_date: '2026-08-14',
                actor_name: 'Директор Історії',
                action: 'reset',
                details: 'скинув явку (видалено відміток: 2)',
                created_at: '2026-08-14T14:00:00+03:00',
            },
        ]);
        renderDossier();

        expect(await screen.findByText('Історія змін явки')).toBeInTheDocument();
        expect(
            screen.getByText('перезаписав явку всіх бригадирів: відсутній (Прогул)'),
        ).toBeInTheDocument();
        expect(screen.getByText('скинув явку (видалено відміток: 2)')).toBeInTheDocument();
    });

    it('hides the section entirely for a worker nobody has rewritten', async () => {
        renderDossier();

        // The marks block renders — the change log must not.
        expect(await screen.findByText('Історія відміток (Сьогодні)')).toBeInTheDocument();
        expect(screen.queryByText('Історія змін явки')).not.toBeInTheDocument();
    });
});

/**
 * The top tier manages its own (owner decision, batch 6).
 *
 * A director used to see another director's dossier read-only: the role select
 * was hidden, «Директор» was missing from every dropdown, and the delete button
 * was labelled «Творець» for every «Керівник». Only the very first account is
 * meant to be untouchable.
 */
describe('WorkerDossierModal role ladder', () => {
    const peerDirector = { ...worker, id: 9, system_role: 'director' };
    const founder = { ...worker, id: 1, system_role: 'super_admin' };

    it('lets a director change a peer director and offers the whole top tier', async () => {
        renderDossier({ worker: peerDirector, canGrantElite: true });

        const select = await screen.findByDisplayValue('Директор');
        expect(select).toBeEnabled();
        const options = [...select.querySelectorAll('option')].map((o) => o.textContent);
        expect(options).toContain('Директор');
        expect(options).toContain('Керівник');
        expect(options).toContain('Працівник');
    });

    it('still locks the section for a foreman looking at a peer foreman', async () => {
        const peerForeman = { ...worker, id: 11, system_role: 'sub_admin' };
        renderDossier({ worker: peerForeman, canGrantElite: true, viewerRole: 'sub_admin' });

        expect(await screen.findByText(/Системна роль/)).toBeInTheDocument();
        expect(screen.queryByDisplayValue('Бригадир')).not.toBeInTheDocument();
        expect(screen.getByText(/може змінити лише вищий керівник/)).toBeInTheDocument();
    });

    it('offers deletion for a peer director but never for the very first account', async () => {
        const { unmount } = renderDossier({ worker: peerDirector, canGrantElite: true });
        expect(await screen.findByRole('button', { name: 'Видалити' })).toBeEnabled();
        unmount();

        renderDossier({ worker: founder, canGrantElite: true });
        expect(await screen.findByRole('button', { name: 'Творець' })).toBeDisabled();
    });
});

describe('WorkerDossierModal override-all correction', () => {
    it('sends the mark to every foreman via override-day, not a single att row', async () => {
        vi.mocked(directorApi.overrideDayAttendance).mockResolvedValue({
            status: 'success',
            message: 'Явку перезаписано в усіх бригадирів (змін: 2)',
        });
        renderDossier();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Перезаписати явку в усіх бригадирів' }),
        );

        await waitFor(() => {
            expect(directorApi.overrideDayAttendance).toHaveBeenCalledWith(7, '2026-08-14', {
                is_present: true,
                hours: 9,
                minutes: 0,
                absence_reason: null,
            });
        });
    });
});
