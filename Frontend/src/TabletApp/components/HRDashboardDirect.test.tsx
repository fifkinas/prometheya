import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import HRDashboardBody, { type HrTab } from './HRDashboardDirect';

/**
 * What is left of the HR manager's own screen: «Календар» (on «Люди › Явка»)
 * and the trainees' panels (on «Люди › Стажування»), for a reader of «Люди»
 * without the panel's door.
 *
 * Since «Р-27d» 3d-1 the list, «До заповнення», the posts, the payments and
 * «Картка працівника» left it: their tests moved to where each act lives now —
 * `PeopleRoster.test.tsx` (the one list, its chips, the sheet),
 * `PersonPageBody.test.tsx` (the card), `PanelApp.test.tsx` («Оплати»,
 * «Посади»).
 */

const session = vi.hoisted(() => ({
    permissions: ['view_all_logs', 'register_workers'],
}));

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
                    starts_on: '2026-09-01',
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
        refetch: vi.fn(),
    }),
}));
// The calendar is tested where it lives; what belongs here is that the body
// hands it the panel's one card (R4).
vi.mock('@/features/control-panel/sections/HRTab', () => ({
    default: ({ onOpenPerson }: { onOpenPerson?: (workerId: number) => void }) => (
        <div>
            Календар явки
            <button type="button" onClick={() => onOpenPerson?.(2)}>
                Картка працівника: Пайщик Павло
            </button>
        </div>
    ),
}));
// The control panel's two trial components, stubbed: they are tested where
// they live, and what belongs here is that HR's body mounts them (the «Э»
// review — she had no door to «Завершити стажування зараз»).
vi.mock('@/features/control-panel/sections/people/TraineePromotionsPanel', () => ({
    default: ({ workers }: { workers: unknown[] }) => (
        <div>Питання про стажування: {workers.length}</div>
    ),
    TraineeStagesPanel: ({ workers }: { workers: unknown[] }) => (
        <div>Стажування триває: {workers.length}</div>
    ),
}));

function renderBody(
    over: { only?: readonly HrTab[]; onOpenPerson?: (workerId: number) => void } = {},
) {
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
                            only={over.only}
                            onOpenPerson={over.onOpenPerson}
                        />
                    </MemoryRouter>
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

describe('HRDashboardBody', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        session.permissions = ['view_all_logs', 'register_workers'];
    });

    it('opens on the calendar, as it always did', () => {
        renderBody();

        expect(screen.getByText('Календар явки')).toBeInTheDocument();
        expect(screen.queryByText(/Питання про стажування/)).not.toBeInTheDocument();
    });

    it('draws no list, form, posts or payments of its own any more', () => {
        session.permissions = [
            'view_all_logs',
            'register_workers',
            'manage_posts',
            'export_salary',
            'archive_workers',
        ];
        renderBody();

        expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
            'Календар',
            'Стажування',
        ]);
        expect(screen.queryByText('Новенький Назар')).not.toBeInTheDocument();
    });

    // «Р-27d» 3d-3: out of «Список», onto «Стажування» — a tab of «Люди».
    it('puts the trial questions and the running stages on «Стажування»', async () => {
        const user = userEvent.setup();
        renderBody();

        await user.click(screen.getByRole('tab', { name: 'Стажування' }));

        expect(screen.getByText('Питання про стажування: 3')).toBeInTheDocument();
        expect(screen.getByText('Стажування триває: 3')).toBeInTheDocument();
    });

    it('mounts neither trial panel without register_workers', () => {
        session.permissions = ['view_all_logs'];
        renderBody();

        expect(screen.queryByRole('tab', { name: 'Стажування' })).not.toBeInTheDocument();
        expect(screen.queryByText(/Питання про стажування/)).not.toBeInTheDocument();
        expect(screen.queryByText(/Стажування триває/)).not.toBeInTheDocument();
    });

    it('draws one section without a strip when the panel mounts it alone', () => {
        renderBody({ only: ['hr-trainees'] });

        expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
        expect(screen.getByText('Питання про стажування: 3')).toBeInTheDocument();
    });

    it('hands the calendar the panel’s one card (R4)', async () => {
        const user = userEvent.setup();
        const onOpenPerson = vi.fn();
        renderBody({ only: ['hr-calendar'], onOpenPerson });

        await user.click(screen.getByRole('button', { name: 'Картка працівника: Пайщик Павло' }));

        expect(onOpenPerson).toHaveBeenCalledWith(2);
    });
});
