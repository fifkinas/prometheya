import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import PeopleTab from './PeopleTab';
import { adminApi, type StaffMember } from '@/api/admin.api';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/admin.api', () => ({
    adminApi: {
        // The count beside «Не пройшли стажування» («К-N16b»).
        getFailedTrainees: vi.fn(),
    },
}));
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: {
            getTraineePromotions: vi.fn(),
            resolveTraineePromotion: vi.fn(),
        },
    };
});
vi.mock('@/features/staff/FailedTraineesPanel', () => ({
    default: () => <div>Ті, хто не пройшов стажування</div>,
}));

const person = (over: Partial<StaffMember>): StaffMember => ({
    id: 1,
    full_name: 'Іваненко Іван',
    unique_code: '014',
    specialization: 'solderer',
    system_role: 'worker',
    is_hidden: false,
    today_total: 0,
    today_output: 0,
    spec_order: 50,
    ...over,
});

function renderTab(over: { canRegister?: boolean; canArchive?: boolean } = {}) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <PeopleTab
            workers={[person({ id: 3, full_name: 'Петренко Петро' })]}
            canRegister={over.canRegister ?? true}
            canArchive={over.canArchive ?? true}
            loadData={vi.fn()}
        />,
        {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={queryClient}>
                    <ToastProvider>
                        <ConfirmProvider>{children}</ConfirmProvider>
                    </ToastProvider>
                </QueryClientProvider>
            ),
        },
    );
}

const sectionTabs = () => screen.getByRole('tablist', { name: 'Розділи' });

beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([]);
    vi.mocked(adminApi.getFailedTrainees).mockResolvedValue([]);
});

/**
 * «Люди › Стажування» behind the door («Р-27d» 3d-1): the decisions due, the
 * stages, and «Не пройшли» — moved here from the people list's inner row.
 */
describe('«Стажування» in «Люди»', () => {
    it('counts the failed trainees beside their own section', async () => {
        vi.mocked(adminApi.getFailedTrainees).mockResolvedValue([
            {
                id: 21,
                unique_code: '301',
                full_name: 'Стажер Степан',
                specialization: 'trainee',
                system_role: 'worker',
                archived_at: '2026-09-12T14:05:00+03:00',
                archived_by: 'Бригадир Перший',
                archive_reason: 'internship_failed',
            },
        ]);
        renderTab();

        const tab = await within(sectionTabs()).findByRole('tab', {
            name: /Не пройшли стажування/,
        });
        await waitFor(() => expect(tab).toHaveTextContent('Не пройшли стажування1'));
    });

    it('reaches the failed trainees in one tap, never through the archive', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click(within(sectionTabs()).getByRole('tab', { name: /Не пройшли стажування/ }));

        expect(screen.getByText('Ті, хто не пройшов стажування')).toBeInTheDocument();
    });

    it('offers no «Не пройшли» to a viewer who may not archive anybody', () => {
        renderTab({ canArchive: false });

        expect(screen.queryByText(/Не пройшли стажування/)).not.toBeInTheDocument();
        expect(adminApi.getFailedTrainees).not.toHaveBeenCalled();
    });
});

/**
 * «Стажування закінчилось» — the office door to the questions the leads'
 * tablets put up («Е6», «Р-17»), at the head of «Стажування».
 */
describe('trial periods waiting for an answer, in «Люди»', () => {
    const QUESTION = {
        id: 7,
        worker_id: 3,
        worker_name: 'Петренко Петро',
        spec_code: 'trial_solderer',
        spec_label: 'Стажер паяльщик',
        qualifying_days: 5,
        ended_on: '2026-09-01',
        choices: [{ code: 'solderer', label: 'Паяльщик' }],
    };

    it('shows nothing on a day when nobody finished a trial', async () => {
        renderTab();

        await waitFor(() => expect(staffApi.getTraineePromotions).toHaveBeenCalled());
        expect(screen.queryByText('Стажування закінчилось')).not.toBeInTheDocument();
    });

    it('asks the question at the head of «Стажування»', async () => {
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        renderTab();

        expect(await screen.findByText('Стажування закінчилось')).toBeInTheDocument();
    });

    it('asks nobody who may not put a person on a post', async () => {
        // The route is behind register_workers; drawing the question for a
        // viewer without it would only tease a 403.
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        renderTab({ canRegister: false });

        // Without the right only «Не пройшли» is drawn, so there is no tab row.
        expect(
            await screen.findByRole('region', { name: 'Не пройшли стажування' }),
        ).toBeInTheDocument();
        expect(screen.queryByText('Стажування закінчилось')).not.toBeInTheDocument();
        expect(staffApi.getTraineePromotions).not.toHaveBeenCalled();
    });
});
