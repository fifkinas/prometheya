/**
 * «HR-календар» before anybody has said anything about the day.
 *
 * Between midnight and the first submitted shift the tab used to show
 * «Лікарняні 0 · Відпустки 0 · Свій рахунок 0 · Прогули 0» in red-flanked
 * cards, which reads as a statement about the plant when it is only a
 * statement about the clock — and «Без відмітки: 66» in danger colours, every
 * single morning. Owner, 26.08.2026:
 * «если там все по нулям тогда просто это не показывать»,
 * «писать что еще никто не сдал явку».
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import HRTab from './HRTab';
import type { StaffMember } from '@/api/admin.api';
import type { LiveAttendanceRow } from '@/api/director.api';
import type { DashboardData } from './useDirectorData';

vi.mock('@/api/director.api', () => ({
    directorApi: { downloadAttendanceMerge: vi.fn() },
}));
vi.mock('@/features/staff/WorkerCardModal', () => ({ default: () => null }));

const ATT_DATE = '2026-08-26';

const worker = (over: Partial<StaffMember>): StaffMember => ({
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

const WORKERS = [
    worker({ id: 1, full_name: 'Іваненко Іван', unique_code: '014' }),
    worker({ id: 2, full_name: 'Петренко Петро', unique_code: '027' }),
    worker({ id: 3, full_name: 'Яременко Юрій', unique_code: '031' }),
];

const marked = (workerId: number, isPresent: boolean, reason?: string): LiveAttendanceRow => ({
    worker_id: workerId,
    worker_name: 'Іваненко Іван',
    specialization: 'solderer',
    has_conflict: false,
    marks: [
        {
            att_id: workerId * 10,
            foreman: 'Шпак Олена',
            is_present: isPresent,
            hours: isPresent ? 8 : 0,
            minutes: 0,
            live_hours: isPresent ? 8 : 0,
            live_minutes: 0,
            ...(reason === undefined ? {} : { absence_reason: reason }),
        },
    ],
});

function renderTab(liveAttendance: LiveAttendanceRow[]) {
    const data: DashboardData = {
        liveShifts: [],
        analytics: null,
        liveAttendance,
        workers: WORKERS,
        phasesData: [],
        materials: [],
        specs: [],
    };
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(
        <HRTab
            data={data}
            showDrafts={false}
            attDate={ATT_DATE}
            setAttDate={vi.fn()}
            canDownload={false}
            viewerRole="hr"
            viewerCode={null}
        />,
        { wrapper },
    );
}

/**
 * A counter card by its own aria-label, not by its text: the status filter
 * chips above the grid carry the same words («Присутні», «Прогули»), and a
 * text query cannot tell a filter from a figure.
 */
const CARDS = {
    listed: 'Показати весь штат',
    unmarked: 'Показати тих, кого ніхто не відмітив',
    present: 'Показати присутніх',
    absent: 'Показати відсутніх',
    sick: 'Показати лікарняні',
    vacation: 'Показати відпустки',
    personal: 'Показати відгули',
    truancy: 'Показати прогули',
} as const;

const counter = (key: keyof typeof CARDS) => screen.queryByRole('button', { name: CARDS[key] });

describe('the HR calendar before the first shift is handed in', () => {
    it('says so, instead of reporting four zeros', () => {
        renderTab([]);

        expect(screen.getByText('Ще ніхто не здав явку')).toBeInTheDocument();
        expect(counter('sick')).not.toBeInTheDocument();
        expect(counter('vacation')).not.toBeInTheDocument();
        expect(counter('personal')).not.toBeInTheDocument();
        expect(counter('truancy')).not.toBeInTheDocument();
        expect(counter('present')).not.toBeInTheDocument();
    });

    it('keeps the two numbers that are true at that hour', () => {
        renderTab([]);

        expect(counter('listed')).toBeInTheDocument();
        expect(counter('unmarked')).toBeInTheDocument();
    });

    it('leaves «Без відмітки» uncoloured — an unmarked plant at 08:00 is normal', () => {
        renderTab([]);

        expect(counter('unmarked')?.innerHTML).not.toMatch(/danger/);
    });
});

describe('the HR calendar once somebody has been marked', () => {
    it('brings every reason counter back the moment one person is present', () => {
        renderTab([marked(1, true)]);

        expect(screen.queryByText('Ще ніхто не здав явку')).not.toBeInTheDocument();
        expect(counter('present')).toBeInTheDocument();
        expect(counter('sick')).toBeInTheDocument();
        expect(counter('truancy')).toBeInTheDocument();
    });

    it('counts an absence as a decision too, not as silence', () => {
        // A day where the only news is that somebody is off sick is still a
        // day somebody has reported on.
        renderTab([marked(2, false, 'Лікарняний')]);

        expect(screen.queryByText('Ще ніхто не здав явку')).not.toBeInTheDocument();
        expect(counter('absent')).toBeInTheDocument();
    });
});
