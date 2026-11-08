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
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import { foremanApi } from '@/api/foreman.api';
import HRTab from './HRTab';
import type { StaffMember } from '@/api/admin.api';
import type { LiveAttendanceRow } from '@/api/director.api';
import type { DashboardData } from './useDirectorData';
import { todayLocalISO } from '@/lib/date';

vi.mock('@/api/director.api', () => ({
    directorApi: { downloadAttendanceMerge: vi.fn() },
}));
vi.mock('@/features/staff/WorkerCardModal', () => ({ default: () => null }));
// The session answer, which this tab reads for one thing only: whether the
// person looking at it wants the employment wash drawn (batch «Д7»).
vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn() } }));

const ATT_DATE = '2026-08-26';

const worker = (over: Partial<StaffMember>): StaffMember => ({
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

function renderTab(
    liveAttendance: LiveAttendanceRow[],
    workers: StaffMember[] = WORKERS,
    showTint = true,
    over: { viewerRank?: number | null; attDate?: string } = {},
) {
    vi.mocked(foremanApi.checkSession).mockResolvedValue({
        status: 'success',
        worker_id: '014',
        role: 'hr',
        permissions: [],
        ui_settings: { show_employment_tint: showTint, show_present: true, show_absent: true },
    });
    const data: DashboardData = {
        liveShifts: [],
        analytics: null,
        liveAttendance,
        workers,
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
            attDate={over.attDate ?? ATT_DATE}
            setAttDate={vi.fn()}
            canDownload={false}
            viewerRole="hr"
            viewerRank={over.viewerRank ?? null}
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
    it('counts the present and says in words that nobody is away', () => {
        // «Р-27», pass 3: five reason cards all at «0» read as five facts;
        // the sentence says the one fact there is.
        renderTab([marked(1, true)]);

        expect(screen.queryByText('Ще ніхто не здав явку')).not.toBeInTheDocument();
        expect(counter('present')).toBeInTheDocument();
        expect(
            screen.getByText(/немає: ні лікарняних, ні відпусток, ні прогулів/),
        ).toBeInTheDocument();
        expect(counter('sick')).not.toBeInTheDocument();
        expect(counter('truancy')).not.toBeInTheDocument();
    });

    it('brings every reason counter back the moment one person is away', () => {
        renderTab([marked(1, true), marked(2, false, 'Лікарняний')]);

        expect(counter('sick')).toBeInTheDocument();
        expect(counter('truancy')).toBeInTheDocument();
        expect(screen.queryByText(/немає: ні лікарняних/)).not.toBeInTheDocument();
    });

    it('counts an absence as a decision too, not as silence', () => {
        // A day where the only news is that somebody is off sick is still a
        // day somebody has reported on.
        renderTab([marked(2, false, 'Лікарняний')]);

        expect(screen.queryByText('Ще ніхто не здав явку')).not.toBeInTheDocument();
        expect(counter('absent')).toBeInTheDocument();
    });
});

/**
 * «Офіційно» and «неофіційно», the owner's ask of 27.08.2026.
 *
 * The colour is the whole feature: HR reads this screen to find the people
 * whose paperwork is not done, and a badge saying so on sixty cards would bury
 * the one thing the calendar is for — who is here today. So it is a wash, and
 * it is asserted by its class, because a decorative layer is aria-hidden on
 * purpose and has no accessible name to look it up by.
 */
describe('how the plant employs somebody', () => {
    const OFFICIAL = worker({ id: 1, full_name: 'Іваненко Іван', employment_kind: 'official' });
    const UNOFFICIAL = worker({
        id: 2,
        full_name: 'Петренко Петро',
        employment_kind: 'unofficial',
    });
    const UNSAID = worker({ id: 3, full_name: 'Яременко Юрій' });

    it('washes the card green for one and red for the other', () => {
        const { container } = renderTab([], [OFFICIAL, UNOFFICIAL]);

        expect(container.querySelectorAll('.bg-success\\/8')).toHaveLength(1);
        expect(container.querySelectorAll('.bg-danger\\/8')).toHaveLength(1);
    });

    it('washes a paper trainee amber — neither settled nor wrong', () => {
        // D2: a third state, and one that is expected to END. Green would say
        // the paperwork is done and red would say it is broken; amber is what
        // this product uses for a state somebody still has to act on.
        const { container } = renderTab(
            [],
            [worker({ id: 5, full_name: 'Стажук Степан', employment_kind: 'trainee' })],
        );

        expect(container.querySelectorAll('.bg-warning\\/8')).toHaveLength(1);
        expect(container.querySelector('.bg-success\\/8')).toBeNull();
        expect(container.querySelector('.bg-danger\\/8')).toBeNull();
    });

    it('leaves the card alone when nobody has said', () => {
        // NULL is «не вказано», not «неофіційно». Tinting it red would accuse
        // the plant of something the database does not know.
        const { container } = renderTab([], [UNSAID]);

        expect(container.querySelector('.bg-success\\/8')).toBeNull();
        expect(container.querySelector('.bg-danger\\/8')).toBeNull();
    });

    it('offers no filter at all on a roster that has never been filled in', () => {
        // Before HR works through «До заповнення» the column is empty for
        // everybody, and a filter with nothing to narrow is a control that
        // answers every choice with an empty screen.
        renderTab([], [UNSAID]);

        expect(screen.queryByLabelText('Оформлення')).not.toBeInTheDocument();
    });

    it('narrows the roster to one kind', async () => {
        const user = userEvent.setup();
        renderTab([], [OFFICIAL, UNOFFICIAL, UNSAID]);

        await user.selectOptions(screen.getByLabelText('Оформлення'), 'unofficial');

        expect(screen.getByText('Петренко Петро')).toBeInTheDocument();
        expect(screen.queryByText('Іваненко Іван')).not.toBeInTheDocument();
        expect(screen.queryByText('Яременко Юрій')).not.toBeInTheDocument();
    });

    it('draws no wash at all for somebody who turned it off', async () => {
        // Batch «Д7»: the setting belongs to the account, so this same board
        // is painted for one person in the office and plain for another. The
        // wash arrives with the session answer, hence the wait.
        const { container } = renderTab([], [OFFICIAL, UNOFFICIAL], false);

        await waitFor(() => expect(container.querySelector('.bg-success\\/8')).toBeNull());
        expect(container.querySelector('.bg-danger\\/8')).toBeNull();
        // What they turned off is the colours, not the question: the filter is
        // still on the screen.
        expect(screen.getByLabelText('Оформлення')).toBeInTheDocument();
    });

    it('writes the first working day out with its year', () => {
        // «з 01.09» is how a start date is written, because it is always within
        // the next few weeks. Most of these are years old.
        renderTab(
            [],
            [worker({ id: 4, full_name: 'Старий Степан', employed_since: '2019-04-01' })],
        );

        // Two queries, because the date is its own element — it is the half
        // that stays ink-coloured while the label fades.
        expect(screen.getByText(/Працює з/)).toBeInTheDocument();
        expect(screen.getByText('01.04.2019')).toBeInTheDocument();
    });
});

/**
 * Whose card the HR manager may open («Л-2d», fix 8).
 *
 * The ladder in `SYSTEM_ROLE_RANK` holds the seven builtin codes and nothing
 * else, and most of the plant wears a post bundle that is not among them — so
 * every card here read as rank 0 and the calendar offered a peer's card to
 * somebody the server then answered 403. The rank rides on the row now, and
 * the table is only the fallback for a client older than the server.
 */
describe('the HR calendar and the rank on the row', () => {
    const TODAY = todayLocalISO();

    it('does not offer a peer’s card, even on a bundle the ladder never heard of', () => {
        renderTab(
            [],
            [
                worker({ id: 1, full_name: 'Іваненко Іван' }),
                // «Шпак Жанна» after «Л-2c»: the group leader's own post bundle,
                // rank 4 — level with the HR manager, who may not edit her.
                worker({
                    id: 2,
                    full_name: 'Шпак Жанна',
                    unique_code: '028',
                    system_role: 'post_12',
                    role_rank: 4,
                }),
            ],
            true,
            { viewerRank: 4, attDate: TODAY },
        );

        expect(screen.getByLabelText('Картка працівника: Іваненко Іван')).toBeInTheDocument();
        expect(screen.queryByLabelText('Картка працівника: Шпак Жанна')).not.toBeInTheDocument();
    });

    it('falls back to the builtin ladder for a row that carries no rank', () => {
        // Yesterday's bundle against today's server: the foreman is rank 3 by
        // the table, the HR manager is 4, and the card stays open to her.
        renderTab(
            [],
            [
                worker({
                    id: 2,
                    full_name: 'Шпак Жанна',
                    unique_code: '028',
                    system_role: 'sub_admin',
                }),
            ],
            true,
            { viewerRank: 4, attDate: TODAY },
        );

        expect(screen.getByLabelText('Картка працівника: Шпак Жанна')).toBeInTheDocument();
    });
});
