import { useState, type ComponentProps } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { adminApi } from '@/api/admin.api';
import { directorApi } from '@/api/director.api';
import { staffApi } from '@/api/staff.api';
import { foremanApi } from '@/api/foreman.api';
import HRTab from './HRTab';
import PersonPageBody from '@/features/people/PersonPageBody';
import RosterPanelRaw from './widgets/RosterPanel';
import StatsRow from './widgets/StatsRow';
import {
    formatMarkClock,
    matchesStatusFilter,
    resolveAttendanceStatus,
    type RosterStatusFilter,
} from './director.utils';
import type { DashboardData } from './useDirectorData';
import type { LiveAttendanceMark, LiveAttendanceRow } from '@/api/director.api';
import type { StaffMember } from '@/api/admin.api';
import { todayLocalISO } from '@/lib/date';
import { expectNoA11yViolations } from '@/test/a11y';

// The calendar's one call to the outside world. Everything else in this file is
// pure rendering, so this is the whole mock surface.
vi.mock('@/api/director.api', () => ({
    directorApi: {
        downloadAttendanceMerge: vi.fn().mockResolvedValue(undefined),
        // The person page's «Явка» change log, read when the card opens.
        getAttendanceHistory: vi.fn(),
    },
}));

// The person page is the rest of what this screen can call: it loads the post
// list, the person's contacts and rights, then saves the lot through one
// endpoint.
vi.mock('@/api/admin.api', () => ({
    adminApi: {
        updateWorkerProfile: vi.fn(),
        getWorkerContacts: vi.fn(),
        getWorkerRights: vi.fn(),
    },
}));
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return { ...actual, staffApi: { getSpecializations: vi.fn() } };
});
// Since «Е5» the roster names a post through the dictionary, and the hook that
// does it reads the session first to learn whether it may ask. These tests are
// about which cards are on screen, not about what they are captioned, so the
// viewer here holds no rights and every card reads the shipped map — the
// wording the assertions below were written against.
vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn() } }));

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.downloadAttendanceMerge).mockResolvedValue(undefined);
    vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
    vi.mocked(adminApi.getWorkerContacts).mockResolvedValue({ phone: null, email: null });
    vi.mocked(directorApi.getAttendanceHistory).mockResolvedValue([]);
    vi.mocked(adminApi.getWorkerRights).mockRejectedValue(new Error('немає'));
    vi.mocked(foremanApi.checkSession).mockResolvedValue({ status: 'success', permissions: [] });
    vi.mocked(staffApi.getSpecializations).mockResolvedValue({
        posts: [
            { value: 'trainee', label: 'Стажер' },
            { value: 'solderer', label: 'Пайщик' },
            { value: 'welder', label: 'Зварювальник' },
        ],
    });
});

/**
 * The roster with a query client around it.
 *
 * Every `<RosterPanel>` below is this one: the post on a card is a query since
 * «Е5», and a component that reads one cannot be rendered bare. A fresh client
 * per mount, so one test's dictionary cannot reach the next.
 */
function RosterPanel(props: ComponentProps<typeof RosterPanelRaw>) {
    const [client] = useState(
        () => new QueryClient({ defaultOptions: { queries: { retry: false } } }),
    );
    return (
        <QueryClientProvider client={client}>
            <RosterPanelRaw {...props} />
        </QueryClientProvider>
    );
}

/**
 * The director must be able to see everyone, not only who is missing.
 *
 * The roster's chip row was four absence reasons plus a reset button called
 * «Всі відсутні», and the HR calendar skipped anyone present by construction —
 * between them the panel could genuinely only answer one question. These tests
 * pin the three states apart: present, absent, and nobody-decided-yet.
 */

const worker = (id: number, name: string, over: Partial<StaffMember> = {}): StaffMember => ({
    id,
    unique_code: String(100 + id),
    full_name: name,
    specialization: 'solderer',
    system_role: 'worker',
    is_hidden: false,
    today_total: 0,
    today_output: 0,
    spec_order: id,
    ...over,
});

const mark = (over: Partial<LiveAttendanceMark> = {}): LiveAttendanceMark => ({
    att_id: 1,
    foreman: 'Бражник Станіслав',
    is_present: true,
    hours: 9,
    minutes: 0,
    live_hours: 9,
    live_minutes: 0,
    // Already in Europe/Kyiv when it leaves the backend (+03:00 in August).
    marked_at: '2026-08-20T09:14:23+03:00',
    ...over,
});

const row = (workerId: number, name: string, marks: LiveAttendanceMark[]): LiveAttendanceRow => ({
    worker_id: workerId,
    worker_name: name,
    specialization: 'solderer',
    marks,
    has_conflict: false,
});

const PRESENT = worker(1, 'Присутній Петро');
const SICK = worker(2, 'Хворий Іван');
const TRUANT = worker(3, 'Прогуляв Микола');
const UNMARKED = worker(4, 'Ніхто Не Вирішив');

const WORKERS = [PRESENT, SICK, TRUANT, UNMARKED];
const ATTENDANCE = [
    row(PRESENT.id, PRESENT.full_name, [mark()]),
    row(SICK.id, SICK.full_name, [
        mark({ att_id: 2, is_present: false, hours: 0, minutes: 0, absence_reason: 'sick' }),
    ]),
    row(TRUANT.id, TRUANT.full_name, [
        mark({ att_id: 3, is_present: false, hours: 0, minutes: 0, absence_reason: null }),
    ]),
    // UNMARKED is deliberately absent from the board: nobody has touched him.
];

describe('resolveAttendanceStatus', () => {
    it('tells "nobody decided" apart from "absent"', () => {
        // Collapsing the two is the mistake that made every unmarked person
        // read as a truant, and the roster look like a list of absentees.
        expect(resolveAttendanceStatus(undefined).kind).toBe('unmarked');
        expect(resolveAttendanceStatus(row(9, 'Порожній', [])).kind).toBe('unmarked');
        expect(resolveAttendanceStatus(ATTENDANCE[1]).kind).toBe('absent');
    });

    it('an absence with no reason is «Прогул», the backend default', () => {
        const status = resolveAttendanceStatus(ATTENDANCE[2]);
        expect(status.reason?.id).toBe('truancy');
    });

    it('shows the hours that have actually elapsed, not the optimistic entry', () => {
        const status = resolveAttendanceStatus(
            row(5, 'Ранній', [mark({ hours: 9, minutes: 0, live_hours: 3, live_minutes: 30 })]),
        );
        expect(status.hours).toBe(3);
        expect(status.minutes).toBe(30);
        // Still a full-day mark, so the chip stays green.
        expect(status.isStandard).toBe(true);
    });

    it('carries when the mark was made, and null when nothing knows', () => {
        expect(resolveAttendanceStatus(ATTENDANCE[0]).markedAt).toBe('2026-08-20T09:14:23+03:00');
        // Rows written before e4a9c7b2f651 whose shift could not date them.
        expect(
            resolveAttendanceStatus(row(7, 'Старий', [mark({ marked_at: null })])).markedAt,
        ).toBe(null);
        expect(resolveAttendanceStatus(undefined).markedAt).toBe(null);
    });

    it('flags a mark from an unsubmitted shift', () => {
        expect(resolveAttendanceStatus(row(6, 'Чернетка', [mark()])).isPreliminary).toBe(false);
        expect(
            resolveAttendanceStatus(row(6, 'Чернетка', [mark({ is_preliminary: true })]))
                .isPreliminary,
        ).toBe(true);
    });
});

describe('formatMarkClock', () => {
    it('reads the hour off the stamp instead of re-zoning it', () => {
        // The backend converts to Europe/Kyiv before sending. A director opening
        // the calendar from another zone must still be told the hour that was on
        // the wall clock in the shop, so the text is read, not re-parsed.
        expect(formatMarkClock('2026-08-20T09:14:23+03:00')).toBe('09:14');
        expect(formatMarkClock('2026-01-15T23:59:00+02:00')).toBe('23:59');
    });

    it('gives back nothing rather than a guess', () => {
        expect(formatMarkClock(null)).toBe('');
        expect(formatMarkClock(undefined)).toBe('');
        expect(formatMarkClock('не дата')).toBe('');
    });
});

describe('matchesStatusFilter', () => {
    const kindOf = (filter: RosterStatusFilter) =>
        WORKERS.filter((w) =>
            matchesStatusFilter(
                resolveAttendanceStatus(ATTENDANCE.find((r) => r.worker_id === w.id)),
                filter,
            ),
        ).map((w) => w.full_name);

    it('«Всі» is the whole roster, unmarked people included', () => {
        expect(kindOf('all')).toEqual(WORKERS.map((w) => w.full_name));
    });

    it('each state selects a different set', () => {
        expect(kindOf('present')).toEqual([PRESENT.full_name]);
        expect(kindOf('absent')).toEqual([SICK.full_name, TRUANT.full_name]);
        expect(kindOf('unmarked')).toEqual([UNMARKED.full_name]);
    });

    it('a reason narrows the absentees rather than the whole roster', () => {
        expect(kindOf('sick')).toEqual([SICK.full_name]);
        expect(kindOf('truancy')).toEqual([TRUANT.full_name]);
        expect(kindOf('vacation')).toEqual([]);
    });
});

/** RosterPanel owns no filter state — MainTab does. This stands in for it. */
function RosterHarness() {
    const [statusFilter, setStatusFilter] = useState<RosterStatusFilter>('all');
    return (
        <RosterPanel
            workers={WORKERS}
            liveAttendance={ATTENDANCE}
            onSelectWorker={() => undefined}
            attDate="2026-08-21"
            viewerCode={null}
            statusFilter={statusFilter}
            setStatusFilter={setStatusFilter}
            showDrafts
            setShowDrafts={() => undefined}
            showTint
        />
    );
}

describe('RosterPanel filter chips', () => {
    it('«Всі» shows everyone, unmarked people included', () => {
        render(<RosterHarness />);
        for (const w of WORKERS) {
            expect(screen.getByText(w.full_name)).toBeInTheDocument();
        }
    });

    it('«Присутні» is reachable at all — it used not to exist', async () => {
        const user = userEvent.setup();
        render(<RosterHarness />);

        await user.click(screen.getByRole('button', { name: 'Присутні' }));

        expect(screen.getByText(PRESENT.full_name)).toBeInTheDocument();
        expect(screen.queryByText(SICK.full_name)).not.toBeInTheDocument();
        expect(screen.queryByText(UNMARKED.full_name)).not.toBeInTheDocument();
    });

    it('«Не відмічені» finds the people nobody has decided about', async () => {
        const user = userEvent.setup();
        render(<RosterHarness />);

        await user.click(screen.getByRole('button', { name: 'Не відмічені' }));

        expect(screen.getByText(UNMARKED.full_name)).toBeInTheDocument();
        expect(screen.queryByText(PRESENT.full_name)).not.toBeInTheDocument();
    });

    it('a reason chip narrows to that reason', async () => {
        const user = userEvent.setup();
        render(<RosterHarness />);

        await user.click(screen.getByRole('button', { name: 'Лікарняний' }));

        expect(screen.getByText(SICK.full_name)).toBeInTheDocument();
        expect(screen.queryByText(TRUANT.full_name)).not.toBeInTheDocument();
    });

    it('the active chip says so, not only in colour', async () => {
        const user = userEvent.setup();
        render(<RosterHarness />);

        expect(screen.getByRole('button', { name: 'Всі' })).toHaveAttribute('aria-pressed', 'true');
        await user.click(screen.getByRole('button', { name: 'Відсутні' }));
        expect(screen.getByRole('button', { name: 'Відсутні' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        expect(screen.getByRole('button', { name: 'Всі' })).toHaveAttribute(
            'aria-pressed',
            'false',
        );
    });

    it('has no accessibility violations', async () => {
        const { container } = render(<RosterHarness />);
        await expectNoA11yViolations(container);
    });
});

/**
 * The roster draws a card for every person it was handed.
 *
 * This is «50 у списку, показано 12» — the director counted the header, counted
 * the cards, and found a tall empty band between the twelfth and the bottom of
 * the panel. The roster was window-virtualized: `calculateRange` collapses to
 * `startIndex = endIndex = 0` whenever the viewport does not overlap the
 * measured span, so `overscan` rows were painted into a container sized for the
 * whole factory. Two goes at keeping that offset honest did not settle it, and
 * at fifty people — seventeen rows — the DOM was never the cost being paid.
 *
 * jsdom reports zero for every box, which is exactly the geometry the old
 * implementation could not survive: it rendered a handful of rows here too.
 * So this is where the regression is cheapest to catch.
 */
describe('RosterPanel renders the whole roster', () => {
    it('draws a card per worker, not a screenful', () => {
        const crowd = Array.from({ length: 50 }, (_, i) => worker(100 + i, `Робітник ${i + 1}`));
        render(
            <RosterPanel
                workers={crowd}
                liveAttendance={[]}
                onSelectWorker={() => undefined}
                attDate="2026-08-21"
                viewerCode={null}
                statusFilter="all"
                setStatusFilter={() => undefined}
                showDrafts
                setShowDrafts={() => undefined}
                showTint
            />,
        );

        expect(screen.getAllByRole('button', { name: /^Відкрити досьє:/ })).toHaveLength(50);
        // The tail specifically: it is the end of the list that used to fall
        // off, and a count alone would pass on the wrong fifty.
        expect(screen.getByText('Робітник 50')).toBeInTheDocument();
    });

    // The order partner from Dnipro («У-1») is on the HR roster the panel reads,
    // and on no floor list: a card here would read «Не потребує відмітки», as
    // if he worked a shift nobody marks.
    it('leaves an outside partner off the floor', () => {
        const partner = worker(9, 'Партнер Із Дніпра', { is_external: true, is_management: true });
        render(
            <RosterPanel
                workers={[PRESENT, partner]}
                liveAttendance={[]}
                onSelectWorker={() => undefined}
                attDate="2026-08-21"
                viewerCode={null}
                statusFilter="all"
                setStatusFilter={() => undefined}
                showDrafts
                setShowDrafts={() => undefined}
                showTint
            />,
        );

        expect(screen.getByText('Присутній Петро')).toBeInTheDocument();
        expect(screen.queryByText('Партнер Із Дніпра')).not.toBeInTheDocument();
    });
});

/**
 * The conflicts band, from the side the roster cares about: it must not move
 * anybody.
 *
 * Leading the grid with conflicts is the obvious answer and the wrong one —
 * invariant 28 fixes the order at «посада → прізвище → id», and a card
 * that jumps while the director is reading it was a fault of its own. The
 * band is how a conflict gets to the top without the person doing so.
 */
describe('RosterPanel conflicts band', () => {
    const together = (name: string, hours: number) => ({
        att_id: hours,
        foreman: name,
        is_present: true,
        hours,
        minutes: 0,
        live_hours: hours,
        live_minutes: 0,
    });
    const disputed: LiveAttendanceRow = {
        ...row(TRUANT.id, TRUANT.full_name, [
            together('Бражник Станіслав', 9),
            together('Шпак Жанна', 6),
        ]),
        has_conflict: true,
    };

    const renderWithConflict = () =>
        render(
            <RosterPanel
                workers={WORKERS}
                liveAttendance={[...ATTENDANCE.slice(0, 2), disputed]}
                onSelectWorker={() => undefined}
                attDate="2026-08-21"
                viewerCode={null}
                statusFilter="all"
                setStatusFilter={() => undefined}
                showDrafts
                setShowDrafts={() => undefined}
                showTint
            />,
        );

    it('names the disputed person above the list', () => {
        renderWithConflict();
        const band = screen.getByRole('region', { name: 'Конфлікти явки' });
        expect(within(band).getByText('Конфлікти (1)')).toBeInTheDocument();
        expect(within(band).getByRole('button', { name: /Прогуляв Микола/ })).toBeInTheDocument();
    });

    it('leaves the grid in the order it was already in', () => {
        renderWithConflict();
        const cards = screen
            .getAllByRole('button', { name: /^Відкрити досьє:/ })
            .map((el) => el.getAttribute('aria-label'));
        // compareWorkers: one post between them, so it is spec_order — and
        // «Прогуляв Микола» is third with a conflict exactly as he was third
        // without one.
        expect(cards).toEqual([
            'Відкрити досьє: Присутній Петро',
            'Відкрити досьє: Хворий Іван',
            'Відкрити досьє: Прогуляв Микола',
            'Відкрити досьє: Ніхто Не Вирішив',
        ]);
    });
});

describe('RosterPanel stealth cards', () => {
    it('says why the person is hidden and who hid them', () => {
        const director = worker(60, 'Директор Ховайло');
        const hidden: StaffMember = {
            ...worker(61, 'Прихований Павло'),
            is_hidden: true,
            stealth_reason: 'Перевірка служби безпеки',
            stealth_set_by_id: director.id,
            stealth_until: '2026-09-01',
        };
        render(
            <RosterPanel
                workers={[director, hidden]}
                liveAttendance={[]}
                onSelectWorker={() => undefined}
                attDate="2026-08-21"
                viewerCode={null}
                statusFilter="all"
                setStatusFilter={() => undefined}
                showDrafts
                setShowDrafts={() => undefined}
                showTint
            />,
        );

        expect(screen.getByText('Перевірка служби безпеки')).toBeInTheDocument();
        // The author ships as an id and is resolved from the roster the panel
        // already holds — and the date is shown the way a director writes one.
        expect(screen.getByText(/Приховав: Директор/)).toBeInTheDocument();
        expect(screen.getByText(/до 01\.09\.2026/)).toBeInTheDocument();
    });
});

const HR_DATA = {
    liveShifts: [],
    analytics: null,
    liveAttendance: ATTENDANCE,
    workers: WORKERS,
    phasesData: [],
    materials: [],
    specs: [],
} satisfies DashboardData;

/**
 * The calendar is a real screen now — a date, an export button, a toast — so it
 * needs the providers those depend on. Nothing here reaches the network: the
 * download is the only call it can make, and it is mocked.
 */
function renderHR(
    over: Partial<{
        data: DashboardData;
        showDrafts: boolean;
        canDownload: boolean;
        viewerRole: string;
        viewerCode: string | null;
        // Which day is on screen, and not a detail: since 27.08.2026 a card on
        // a CLOSED date opens the day's marks instead of the person's card.
        // The default is a day in the past because that is what the calendar is
        // opened on; the tests about the card itself pass today.
        attDate: string;
    }> = {},
) {
    const setAttDate = vi.fn();
    const onOpenPerson = vi.fn();
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const result = render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <CalendarWithCard
                        data={over.data ?? HR_DATA}
                        showDrafts={over.showDrafts ?? false}
                        attDate={over.attDate ?? '2026-08-20'}
                        viewerCode={over.viewerCode ?? null}
                        setAttDate={setAttDate}
                        canDownload={over.canDownload ?? true}
                        viewerRole={over.viewerRole ?? 'hr'}
                        onOpened={onOpenPerson}
                    />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
    return { ...result, setAttDate, onOpenPerson };
}

/**
 * The calendar as the panel mounts it («Р-27d» 3d-1): a tap on a card hands
 * the person to the panel's one card (R4), which the panel draws as the
 * person page. HR has no `submit_reports`, so `usePersonOpener` sends her to
 * the page rather than the drawer — the harness draws its body directly.
 */
function CalendarWithCard({
    onOpened,
    ...props
}: Omit<ComponentProps<typeof HRTab>, 'onOpenPerson'> & { onOpened: (id: number) => void }) {
    const [openId, setOpenId] = useState<number | null>(null);
    const open = props.data.workers.find((w) => w.id === openId) ?? null;
    return (
        <>
            <HRTab
                {...props}
                onOpenPerson={(id) => {
                    onOpened(id);
                    setOpenId(id);
                }}
            />
            {open && (
                <PersonPageBody
                    key={open.id}
                    worker={open}
                    canManageSystem={false}
                    canViewActionLogs={false}
                    canAssignRoles={false}
                    canOverrideAttendance={false}
                    canEditContacts={false}
                    canSeePay={false}
                    canViewProduction={false}
                    canArchive={false}
                    viewerCode={props.viewerCode}
                    viewerRole={props.viewerRole}
                    liveAttendance={props.data.liveAttendance}
                    attDate={props.attDate}
                    loadData={vi.fn()}
                    onClosed={() => setOpenId(null)}
                />
            )}
        </>
    );
}

/**
 * «HR заходит, и у него есть сразу весь список всех» — the owner, 19.08.2026,
 * meaning the people who are here and the people who are not, on one screen.
 *
 * The calendar was built by walking the attendance board and skipping every row
 * that came back unmarked, so a person nobody had decided about was not merely
 * unlabelled — they were not on the screen at all. It now walks the roster and
 * looks attendance up, which is what «Персонал та явка» has done since batch 12.
 */
describe('HRTab lists the whole roster', () => {
    it('opens on everyone, unmarked people included', () => {
        renderHR();

        for (const w of WORKERS) {
            expect(screen.getByText(w.full_name)).toBeInTheDocument();
        }
        expect(screen.getByRole('button', { name: 'Всі' })).toHaveAttribute('aria-pressed', 'true');
    });

    it('says how many of how many are on screen', () => {
        renderHR();
        expect(screen.getByText('4 з 4')).toBeInTheDocument();
    });

    it('«Присутні» narrows to the people who are here', async () => {
        const user = userEvent.setup();
        renderHR();

        await user.click(screen.getByRole('button', { name: 'Присутні' }));

        expect(screen.getByText(PRESENT.full_name)).toBeInTheDocument();
        expect(screen.queryByText(SICK.full_name)).not.toBeInTheDocument();
        expect(screen.queryByText(UNMARKED.full_name)).not.toBeInTheDocument();
    });

    it('«Не відмічені» finds the person nobody has decided about', async () => {
        const user = userEvent.setup();
        renderHR();

        await user.click(screen.getByRole('button', { name: 'Не відмічені' }));

        expect(screen.getByText(UNMARKED.full_name)).toBeInTheDocument();
        expect(screen.queryByText(PRESENT.full_name)).not.toBeInTheDocument();
    });

    it('a reason chip narrows the absentees rather than the whole roster', async () => {
        const user = userEvent.setup();
        renderHR();

        await user.click(screen.getByRole('button', { name: 'Лікарняний' }));

        expect(screen.getByText(SICK.full_name)).toBeInTheDocument();
        expect(screen.queryByText(TRUANT.full_name)).not.toBeInTheDocument();
    });

    it('names who marked each person, and «Ніхто» when nobody did', () => {
        renderHR();

        // shortenName («Бражник Станіслав» → «Бражник С.») — the same rendering
        // the roster uses, so the two screens name one foreman one way.
        expect(screen.getAllByText('Бражник С.').length).toBeGreaterThan(0);
        expect(screen.getByText('Ніхто')).toBeInTheDocument();
    });

    it('says when each person was marked, not when the statement was handed in', () => {
        // «нужно видеть кто отметил и когда» — the owner, 19.08.2026. The board
        // used to answer with the shift's submission time, one value shared by
        // everyone on the statement; this is the person's own mark.
        renderHR();
        expect(screen.getAllByText('· 09:14')).toHaveLength(3);
    });

    it('names the foreman with no hour when the hour is not known', () => {
        // A row from before e4a9c7b2f651 whose shift could not date it. The mark
        // is real and the person made it; the minute is simply not recorded, and
        // a stamp invented for it would read on screen as a fact.
        renderHR({
            data: {
                ...HR_DATA,
                liveAttendance: [row(PRESENT.id, PRESENT.full_name, [mark({ marked_at: null })])],
            },
        });

        expect(screen.getByText('Бражник С.')).toBeInTheDocument();
        expect(screen.queryByText(/· \d\d:\d\d/)).not.toBeInTheDocument();
    });

    it('shows an empty board as a roster nobody has marked yet', () => {
        // Not «сьогодні відсутніх немає»: a day with no marks on it is four
        // people waiting to be marked, and that is the actionable reading.
        renderHR({ data: { ...HR_DATA, liveAttendance: [] } });

        for (const w of WORKERS) {
            expect(screen.getByText(w.full_name)).toBeInTheDocument();
        }
        expect(screen.getAllByText('Ніхто')).toHaveLength(WORKERS.length);
    });

    it('says so when the numbers include unsubmitted shifts', () => {
        renderHR();
        expect(screen.queryByText(/разом із чернетками/)).not.toBeInTheDocument();

        renderHR({ showDrafts: true });
        expect(screen.getByText(/разом із чернетками/)).toBeInTheDocument();
    });

    it('has no accessibility violations', async () => {
        const { container } = renderHR();
        await expectNoA11yViolations(container);
    });
});

describe('HRTab conflicts band', () => {
    it('carries the same band as the roster, on the calendar too', () => {
        // The two screens answer the same question about the same day, so a
        // disagreement visible on one and not the other is a director who
        // settles it or does not depending on which tab they opened.
        const disputed: LiveAttendanceRow = {
            ...row(SICK.id, SICK.full_name, [
                { ...mark(), foreman: 'Бражник Станіслав' },
                { ...mark({ att_id: 7, hours: 4, live_hours: 4 }), foreman: 'Шпак Жанна' },
            ]),
            has_conflict: true,
        };
        renderHR({ data: { ...HR_DATA, liveAttendance: [...ATTENDANCE.slice(0, 1), disputed] } });

        const band = screen.getByRole('region', { name: 'Конфлікти явки' });
        expect(within(band).getByText('Конфлікти (1)')).toBeInTheDocument();
        expect(within(band).getByText(/Бражник С\.: 9г · Шпак Ж\.: 4г/)).toBeInTheDocument();
    });

    it('opens the day rather than the card, even on today', async () => {
        // The card is gated by the ladder and the day modal is not — and a
        // conflict is a question about the day anyway. `attDate` is today
        // here, where a card in the grid WOULD open the personnel card.
        const user = userEvent.setup();
        const disputed: LiveAttendanceRow = {
            ...row(SICK.id, SICK.full_name, [
                { ...mark(), foreman: 'Бражник Станіслав' },
                { ...mark({ att_id: 7, hours: 4, live_hours: 4 }), foreman: 'Шпак Жанна' },
            ]),
            has_conflict: true,
        };
        renderHR({
            attDate: todayLocalISO(),
            data: { ...HR_DATA, liveAttendance: [disputed] },
        });

        const band = screen.getByRole('region', { name: 'Конфлікти явки' });
        await user.click(within(band).getByRole('button', { name: /Хворий Іван/ }));

        expect(await screen.findByRole('dialog', { name: /Явка за / })).toBeInTheDocument();
    });
});

describe('HRTab counters', () => {
    it('are filters — a figure nobody can open was the original complaint', async () => {
        const user = userEvent.setup();
        renderHR();

        await user.click(
            screen.getByRole('button', { name: 'Показати тих, кого ніхто не відмітив' }),
        );

        expect(screen.getByText(UNMARKED.full_name)).toBeInTheDocument();
        expect(screen.queryByText(PRESENT.full_name)).not.toBeInTheDocument();
    });

    it('describe the whole day, not the filtered list', async () => {
        const user = userEvent.setup();
        renderHR();

        const absentCard = () =>
            screen.getByRole('button', { name: 'Показати відсутніх' }).textContent;
        const before = absentCard();

        await user.click(screen.getByRole('button', { name: 'Присутні' }));

        // Narrowing to «Присутні» does not make today's sick leave stop existing.
        expect(absentCard()).toBe(before);
    });
});

describe('HRTab day and export', () => {
    it('lets the day be chosen — it used to be nailed to today', async () => {
        const user = userEvent.setup();
        const { setAttDate } = renderHR();

        const field = screen.getByLabelText('Явка за день');
        expect(field).toHaveValue('2026-08-20');

        await user.clear(field);
        await user.type(field, '2026-08-14');
        expect(setAttDate).toHaveBeenCalled();
    });

    it('offers the Excel button only to a session that may download', () => {
        renderHR({ canDownload: false });
        expect(screen.queryByRole('button', { name: /Вивантажити явку/ })).not.toBeInTheDocument();

        renderHR({ canDownload: true });
        expect(screen.getByRole('button', { name: /Вивантажити явку/ })).toBeInTheDocument();
    });

    it('exports the day on screen, drafts included only when they are shown', async () => {
        const user = userEvent.setup();
        renderHR({ showDrafts: true });

        await user.click(screen.getByRole('button', { name: /Вивантажити явку/ }));

        expect(directorApi.downloadAttendanceMerge).toHaveBeenCalledWith('2026-08-20', 'preview');
    });
});

describe('two people sharing a name', () => {
    it('are two cards in the HR calendar, not one', () => {
        // ix_workers_full_name_lower is deliberately not unique. The list used
        // to be keyed by name, so React kept one card and dropped the other.
        const first = worker(11, 'Коваль Іван Тезка');
        const second = worker(12, 'Коваль Іван Тезка');
        const data = {
            ...HR_DATA,
            workers: [first, second],
            liveAttendance: [
                row(first.id, first.full_name, [
                    mark({ is_present: false, absence_reason: 'sick' }),
                ]),
                row(second.id, second.full_name, [
                    mark({ is_present: false, absence_reason: 'vacation' }),
                ]),
            ],
        } satisfies DashboardData;

        renderHR({ data });
        expect(screen.getAllByText('Коваль Іван Тезка')).toHaveLength(2);
    });
});

/**
 * The owner, 20.08.2026: «поменять ему спецификацию прям на заводе».
 *
 * Trainees become solderers on the day it happens, and the person who has to
 * record it is standing in the shop with this screen open.
 *
 * Since 21.08.2026 the click opens the whole card rather than one dropdown --
 * «hr мог смотреть изменять номера почту, уник код» -- so what is asserted
 * here is that the calendar opens it on the right person and hands it the
 * roster row. The card's own behaviour lives in PersonPageBody.test.tsx.
 *
 * The ladder is the backend's: an HR manager (rank 2) may edit a worker or
 * a senior and nobody else. A card that offered the button and then answered
 * 403 would be the screen telling her she has a right she does not have.
 */
describe('opening a worker card from the calendar', () => {
    // The calendar filters by «Посада» too; the card's own select is the one
    // that offers «Без посади».
    const cardPost = () => {
        const select = screen
            .getAllByLabelText('Посада')
            .find((el) => within(el).queryByRole('option', { name: 'Без посади' }));
        if (!select) throw new Error('the card has no «Посада» select');
        return select;
    };
    // Today, in every test here. On a date that is already over the same click
    // opens «Явка за той день» instead — see «a day that is already over»
    // below — and what is under test in this block is the card, not the day.
    const TODAY = todayLocalISO();

    it('opens the one card for a worker and sends the new post', async () => {
        const user = userEvent.setup();
        const { onOpenPerson } = renderHR({ attDate: TODAY });

        await user.click(
            screen.getByRole('button', { name: /Картка працівника: Присутній Петро/ }),
        );
        expect(onOpenPerson).toHaveBeenCalledWith(PRESENT.id);
        const card = within(await screen.findByRole('tablist', { name: 'Про людину' }));
        expect(card.getByRole('tab', { name: 'Дані' })).toBeInTheDocument();
        await screen.findByRole('option', { name: 'Зварювальник' });
        await user.selectOptions(cardPost(), 'welder');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));
        // Since D1 the post carries the base rights, so the card asks before
        // it sends a post change — the save travels only after the yes.
        await user.click(await screen.findByRole('button', { name: 'Застосувати права посади' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalledTimes(1));
        expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(
            PRESENT.id,
            expect.objectContaining({ specialization: 'welder' }),
        );
    });

    it('sends the post alone, with no pay rate riding along', async () => {
        // The four rate fields were carried back and forth by this card until
        // 26.08.2026 to keep a save from zeroing them. They were never read by
        // any calculation — payroll prices posts, not people — so the whole
        // round trip went (audit M-6) and the payload is now the post itself.
        const user = userEvent.setup();
        const paid = worker(21, 'Оплачений Остап');
        renderHR({ data: { ...HR_DATA, workers: [paid], liveAttendance: [] }, attDate: TODAY });

        await user.click(
            screen.getByRole('button', { name: /Картка працівника: Оплачений Остап/ }),
        );
        await screen.findByRole('option', { name: 'Стажер' });
        await user.selectOptions(cardPost(), 'trainee');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));
        // The D1 confirm again — a post change is a rights event now.
        await user.click(await screen.findByRole('button', { name: 'Застосувати права посади' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalledTimes(1));
        // The one card carries the payroll number on every save (its own
        // contract); a rate field is still nowhere in the payload.
        expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(21, {
            unique_code: paid.unique_code,
            specialization: 'trainee',
        });
    });

    it('opens a foreman card for the HR manager, which it used not to', () => {
        // The complaint of 27.08.2026, and the reason for the whole rank
        // change: «Груп лідер» and the senior solderer hold sub_admin, HR held
        // rank 2, and the strictly-below rule refused her their photograph and
        // their telephone number. From her side there was no difference
        // between those cards and any other, so the refusal read as a broken
        // screen. She is rank 4 now.
        const foreman = worker(31, 'Бригадир Богдан', { system_role: 'sub_admin' });
        renderHR({
            data: { ...HR_DATA, workers: [foreman], liveAttendance: [] },
            attDate: TODAY,
        });

        expect(
            screen.getByRole('button', { name: /Картка працівника: Бригадир Богдан/ }),
        ).toBeInTheDocument();
    });

    it('and still offers nothing on a card the backend would refuse', () => {
        // The step that did not move: full authority. Two ranks above her, and
        // the tier where equals edit equals — neither of which is hers.
        const owner = worker(32, 'Керівник Купава', { system_role: 'super_admin' });
        renderHR({ data: { ...HR_DATA, workers: [owner], liveAttendance: [] }, attDate: TODAY });

        expect(screen.getByText('Керівник Купава')).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: /Картка працівника: Керівник Купава/ }),
        ).not.toBeInTheDocument();
    });

    it('lets «Директор» open the card of a foreman', () => {
        const foreman = worker(31, 'Бригадир Богдан', { system_role: 'sub_admin' });
        renderHR({
            data: { ...HR_DATA, workers: [foreman], liveAttendance: [] },
            viewerRole: 'super_admin',
            attDate: TODAY,
        });

        expect(
            screen.getByRole('button', { name: /Картка працівника: Бригадир Богдан/ }),
        ).toBeInTheDocument();
    });

    it('will not change a card nobody changed', async () => {
        // HR's old «Картка працівника» greyed «Зберегти» out until a field
        // moved. The one card keeps the button live, so what is held here is
        // the outcome: an untouched save asks no post question and sends back
        // the number and the post exactly as they were — nothing else.
        const user = userEvent.setup();
        renderHR({ attDate: TODAY });

        await user.click(
            screen.getByRole('button', { name: /Картка працівника: Присутній Петро/ }),
        );
        await screen.findByRole('option', { name: 'Зварювальник' });
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalledTimes(1));
        expect(
            screen.queryByRole('button', { name: 'Застосувати права посади' }),
        ).not.toBeInTheDocument();
        expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(PRESENT.id, {
            unique_code: PRESENT.unique_code,
            specialization: PRESENT.specialization,
        });
    });
});

/**
 * The owner, 27.08.2026: opening somebody on a date that is already over must
 * say «хто відмітив і о котрій», not offer to edit their post.
 *
 * The card has room for one marker and shows the one the merge would take, so
 * on an old day it answers the wrong question — and «чому стільки годин» is the
 * only question anybody opens an old date to ask. The answer is usually two
 * foremen and two different numbers.
 *
 * Everything asserted here is already in the payload; the modal fetches
 * nothing.
 */
describe('a day that is already over', () => {
    it('opens who marked the person and when, not the card', async () => {
        const user = userEvent.setup();
        renderHR();

        await user.click(screen.getByRole('button', { name: /Явка за день: Присутній Петро/ }));

        const day = within(await screen.findByRole('dialog'));
        expect(day.getByText('Явка за 20.08.2026')).toBeInTheDocument();
        expect(day.getByText(/Бражник/)).toBeInTheDocument();
        // The clock the mark carries, rendered by the same helper the card uses.
        expect(day.getByText(formatMarkClock('2026-08-20T09:14:23+03:00'))).toBeInTheDocument();
    });

    it('says so plainly when nobody marked the person at all', async () => {
        const user = userEvent.setup();
        renderHR();

        await user.click(screen.getByRole('button', { name: /Явка за день: Ніхто Не Вирішив/ }));

        const day = within(await screen.findByRole('dialog'));
        expect(day.getByText(/не відмічав ніхто/)).toBeInTheDocument();
    });

    it('warns when two foremen wrote two different days', async () => {
        const user = userEvent.setup();
        const argued = row(PRESENT.id, PRESENT.full_name, [
            mark(),
            mark({ att_id: 99, foreman: 'Коваль Тарас', hours: 4, marked_at: null }),
        ]);
        renderHR({ data: { ...HR_DATA, workers: [PRESENT], liveAttendance: [argued] } });

        await user.click(screen.getByRole('button', { name: /Явка за день: Присутній Петро/ }));

        const day = within(await screen.findByRole('dialog'));
        expect(day.getByText(/Бражник/)).toBeInTheDocument();
        expect(day.getByText(/Коваль/)).toBeInTheDocument();
        // The merge rule, said out loud on the screen that shows the conflict.
        expect(day.getByText(/У табель іде найменша/)).toBeInTheDocument();
    });

    it('is clickable even on a card the ladder puts out of reach, and offers nothing there', async () => {
        // The deliberate difference from today: reading who marked somebody
        // is not editing them, so the button exists for everybody. What the
        // ladder still decides is the way out of the modal.
        const user = userEvent.setup();
        const owner = worker(32, 'Керівник Купава', { system_role: 'super_admin' });
        renderHR({ data: { ...HR_DATA, workers: [owner], liveAttendance: [] } });

        await user.click(screen.getByRole('button', { name: /Явка за день: Керівник Купава/ }));

        expect(await screen.findByRole('dialog')).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Відкрити картку працівника' }),
        ).not.toBeInTheDocument();
    });

    it('hands the card over when the ladder allows it', async () => {
        const user = userEvent.setup();
        renderHR();

        await user.click(screen.getByRole('button', { name: /Явка за день: Присутній Петро/ }));
        await user.click(await screen.findByRole('button', { name: 'Відкрити картку працівника' }));

        // The one card (R4): the person page, on «Дані».
        expect(await screen.findByRole('tablist', { name: 'Про людину' })).toBeInTheDocument();
        expect(screen.getByLabelText('ID-код')).toBeInTheDocument();
    });
});

/**
 * The owner, 21.08.2026: «выбрать дату когда человек появится у бригадиров».
 *
 * Both screens compare against the date on screen, not against today. That is
 * the half a "hide until the start date" filter usually gets wrong: the
 * calendar is opened on old days constantly, and somebody who started on the
 * 1st was genuinely not in the crew on the 28th.
 */
describe('a hire who has not started yet', () => {
    const FUTURE = worker(9, 'Майбутній Максим', { starts_on: '2026-09-01' });

    it('is off the roster on the day being looked at', () => {
        render(
            <RosterPanel
                workers={[PRESENT, FUTURE]}
                liveAttendance={[]}
                onSelectWorker={() => undefined}
                attDate="2026-08-21"
                viewerCode={null}
                statusFilter="all"
                setStatusFilter={() => undefined}
                showDrafts
                setShowDrafts={() => undefined}
                showTint
            />,
        );

        expect(screen.getByText(PRESENT.full_name)).toBeInTheDocument();
        expect(screen.queryByText(FUTURE.full_name)).not.toBeInTheDocument();
    });

    it('is on it from the day itself', () => {
        render(
            <RosterPanel
                workers={[PRESENT, FUTURE]}
                liveAttendance={[]}
                onSelectWorker={() => undefined}
                attDate="2026-09-01"
                viewerCode={null}
                statusFilter="all"
                setStatusFilter={() => undefined}
                showDrafts
                setShowDrafts={() => undefined}
                showTint
            />,
        );

        expect(screen.getByText(FUTURE.full_name)).toBeInTheDocument();
    });

    it('is out of the HR calendar for that day too', () => {
        // renderHR looks at 2026-08-20.
        renderHR({ data: { ...HR_DATA, workers: [PRESENT, FUTURE], liveAttendance: [] } });

        expect(screen.getByText(PRESENT.full_name)).toBeInTheDocument();
        expect(screen.queryByText(FUTURE.full_name)).not.toBeInTheDocument();
    });

    it('does not disturb anybody already working here', () => {
        // starts_on is null for the whole plant, and stays null: the column
        // was added without a backfill precisely so it means «вже працює».
        render(
            <RosterPanel
                workers={WORKERS}
                liveAttendance={[]}
                onSelectWorker={() => undefined}
                attDate="2026-08-21"
                viewerCode={null}
                statusFilter="all"
                setStatusFilter={() => undefined}
                showDrafts
                setShowDrafts={() => undefined}
                showTint
            />,
        );

        for (const w of WORKERS) expect(screen.getByText(w.full_name)).toBeInTheDocument();
    });
});

describe('StatsRow counters', () => {
    it('«На зміні» and «Відсутні» open the people behind the number', async () => {
        // They were figures with nobody attached: the panel knew who they were
        // and offered no way to ask.
        const user = userEvent.setup();
        const onFocusRoster = vi.fn();
        render(<StatsRow data={HR_DATA} live={false} onFocusRoster={onFocusRoster} />);

        await user.click(screen.getByRole('button', { name: /Показати присутніх/ }));
        expect(onFocusRoster).toHaveBeenCalledWith('present');

        await user.click(screen.getByRole('button', { name: /Показати відсутніх/ }));
        expect(onFocusRoster).toHaveBeenCalledWith('absent');
    });

    it('leaves the figures nobody can act on as plain cards', () => {
        render(<StatsRow data={HR_DATA} live={false} onFocusRoster={() => undefined} />);
        // «Друк сьогодні» filters nothing, so it must not look pressable.
        expect(screen.getAllByRole('button')).toHaveLength(2);
    });

    it('has no accessibility violations', async () => {
        const { container } = render(
            <StatsRow data={HR_DATA} live onFocusRoster={() => undefined} />,
        );
        await expectNoA11yViolations(container);
    });
});

/**
 * The owner, 22.08.2026: «человеку керівнику или бригадиру самого себя показывать нет смысла».
 *
 * A foreman's presence is written when he submits the shift, and nobody ticks
 * management in at all — so his own card is a card with nothing to do on it.
 * The dossier switch «Може відмічати себе» is the one exception.
 *
 * The rule reads THE SWITCH and never the attendance. That is the point of the
 * last test here: a row that appeared or vanished when somebody was marked is
 * exactly the fault this batch is about.
 */
describe('nobody is in their own attendance list', () => {
    const VIEWER = worker(7, 'Дивиться Сам', { unique_code: 'V-007' });

    const renderRoster = (viewerCode: string | null, over: Partial<StaffMember> = {}) =>
        render(
            <RosterPanel
                workers={[...WORKERS, { ...VIEWER, ...over }]}
                liveAttendance={ATTENDANCE}
                onSelectWorker={() => undefined}
                attDate="2026-08-21"
                viewerCode={viewerCode}
                statusFilter="all"
                setStatusFilter={() => undefined}
                showDrafts
                setShowDrafts={() => undefined}
                showTint
            />,
        );

    it('the roster leaves out whoever is looking at it', () => {
        renderRoster(VIEWER.unique_code);

        expect(screen.queryByText(VIEWER.full_name)).not.toBeInTheDocument();
        for (const w of WORKERS) expect(screen.getByText(w.full_name)).toBeInTheDocument();
    });

    it('«Може відмічати себе» puts him back', () => {
        renderRoster(VIEWER.unique_code, { can_mark_self: true });
        expect(screen.getByText(VIEWER.full_name)).toBeInTheDocument();
    });

    it('an unknown viewer hides nobody', () => {
        // A missing payroll number must not quietly cost the board a name.
        renderRoster(null);
        expect(screen.getByText(VIEWER.full_name)).toBeInTheDocument();
    });

    it('the calendar follows the same rule', () => {
        renderHR({
            data: { ...HR_DATA, workers: [...WORKERS, VIEWER] },
            viewerCode: VIEWER.unique_code,
        });

        expect(screen.queryByText(VIEWER.full_name)).not.toBeInTheDocument();
        expect(screen.getByText(PRESENT.full_name)).toBeInTheDocument();
    });

    it('the calendar honours the switch too', () => {
        renderHR({
            data: { ...HR_DATA, workers: [...WORKERS, { ...VIEWER, can_mark_self: true }] },
            viewerCode: VIEWER.unique_code,
        });

        expect(screen.getByText(VIEWER.full_name)).toBeInTheDocument();
    });

    it('who is on screen does not depend on who has been marked', () => {
        // An empty board and a full one produce the same list of cards. If
        // attendance ever crept into this rule, a card would appear or vanish
        // under the director's hand as he worked down the day.
        for (const board of [[], ATTENDANCE]) {
            const view = render(
                <RosterPanel
                    workers={[...WORKERS, VIEWER]}
                    liveAttendance={board}
                    onSelectWorker={() => undefined}
                    attDate="2026-08-21"
                    viewerCode={VIEWER.unique_code}
                    statusFilter="all"
                    setStatusFilter={() => undefined}
                    showDrafts
                    setShowDrafts={() => undefined}
                    showTint
                />,
            );

            expect(view.queryByText(VIEWER.full_name)).not.toBeInTheDocument();
            for (const w of WORKERS) expect(view.getByText(w.full_name)).toBeInTheDocument();
            view.unmount();
        }
    });
});
