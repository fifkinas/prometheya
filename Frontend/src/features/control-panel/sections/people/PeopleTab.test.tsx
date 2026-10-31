import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import PeopleTab from './PeopleTab';
import { adminApi, type StaffMember } from '@/api/admin.api';
import { directorApi } from '@/api/director.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getAttendanceHistory: vi.fn(),
        getWorkerOutput: vi.fn(),
        overrideDayAttendance: vi.fn(),
        resetWorkerAttendance: vi.fn(),
    },
}));
vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getWorkerRights: vi.fn(),
        setWorkerPermission: vi.fn(),
        updateWorkerProfile: vi.fn(),
        changeWorkerPassword: vi.fn(),
        resetWorkerPassword: vi.fn(),
        // «Журнал» is one request per person since «Е7»; it used to filter the
        // plant-wide action log in the browser.
        getWorkerJournal: vi.fn(),
        // The card's table-PIN block.
        getWorkerStationPin: vi.fn(),
        getWorkerBadge: vi.fn(),
        setWorkerStationPin: vi.fn(),
        // The count beside the fourth sub-tab («К-N16b»). The tab strip asks
        // for it, so it is read even when nobody opens that section.
        getFailedTrainees: vi.fn(),
    },
}));
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: {
            getSpecializations: vi.fn(),
            getSpecializationDictionary: vi.fn(),
            getSystemRoles: vi.fn(),
            // «Стажування закінчилось» sits above the section strip since «Е6».
            getTraineePromotions: vi.fn(),
            resolveTraineePromotion: vi.fn(),
        },
    };
});
vi.mock('@/api/foreman.api', () => ({
    foremanApi: {
        archiveWorker: vi.fn(),
        // The post under each name in the list is resolved through the
        // dictionary since «Е5», and the hook behind it reads the session to
        // learn whether it may ask for it at all.
        checkSession: vi.fn(),
    },
}));
// The other two sections run their own queries and are not what these tests
// are about; TabPanel keeps them unmounted until their tab is chosen.
vi.mock('@/features/staff/RegisterWorkerPanel', () => ({
    default: () => <div>Форма реєстрації</div>,
}));
vi.mock('@/features/staff/ArchivedWorkersPanel', () => ({
    default: () => <div>Архів працівників</div>,
}));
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

// Three people whose surnames sort differently from their payroll numbers, so
// a test that finds one by number is not accidentally finding it by position.
const WORKERS = [
    person({ id: 1, full_name: 'Яременко Юрій', unique_code: '003', spec_order: 50 }),
    person({ id: 2, full_name: 'Іваненко Іван', unique_code: '014', spec_order: 50 }),
    person({ id: 3, full_name: 'Петренко Петро', unique_code: '027', spec_order: 50 }),
];

interface Overrides {
    canManageSystem?: boolean;
    canViewActionLogs?: boolean;
    canAssignRoles?: boolean;
    canArchive?: boolean;
    canRegister?: boolean;
    focusWorkerId?: number;
    workers?: StaffMember[];
}

const baseProps = (over: Overrides = {}) => ({
    workers: over.workers ?? WORKERS,
    liveAttendance: [],
    canManageSystem: over.canManageSystem ?? false,
    canViewActionLogs: over.canViewActionLogs ?? false,
    canAssignRoles: over.canAssignRoles ?? over.canManageSystem ?? false,
    canOverrideAttendance: false,
    canRegister: over.canRegister ?? true,
    canArchive: over.canArchive ?? true,
    canSetEmployment: false,
    canViewProduction: false,
    viewerCode: null,
    viewerRole: 'super_admin',
    attDate: '2026-08-14',
    loadData: vi.fn(),
    ...(over.focusWorkerId === undefined ? {} : { focusWorkerId: over.focusWorkerId }),
});

function renderTab(over: Overrides = {}) {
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
    return render(<PeopleTab {...baseProps(over)} />, { wrapper });
}

/**
 * The list rows, in the order they are drawn.
 *
 * The name is read from its own element rather than off the row, because the
 * row also holds the avatar — and where there is no photograph the avatar is
 * the person's initials, which would be prepended to every name here.
 */
const listedNames = () =>
    screen
        .getAllByRole('button')
        // A row is a button carrying a payroll number, which is the only
        // monospaced thing in this section. Matching on trailing digits
        // instead broke the moment a row grew a badge after the number.
        .filter((b) => b.querySelector('.font-mono'))
        .map((b) => b.querySelector('.truncate.font-semibold')?.textContent ?? '');

/** The person's own tabs, told apart from the section strip above them. */
const personTabs = () => screen.getByRole('tablist', { name: 'Про людину' });
const sectionTabs = () => screen.getByRole('tablist', { name: 'Розділи' });

beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    vi.mocked(foremanApi.checkSession).mockResolvedValue({
        status: 'success',
        permissions: ['register_workers'],
    });
    vi.mocked(staffApi.getSpecializations).mockResolvedValue({ posts: [] });
    vi.mocked(staffApi.getSpecializationDictionary).mockResolvedValue([]);
    vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([]);
    vi.mocked(adminApi.getFailedTrainees).mockResolvedValue([]);
    vi.mocked(directorApi.getAttendanceHistory).mockResolvedValue([]);
    vi.mocked(directorApi.getWorkerOutput).mockResolvedValue([]);
    vi.mocked(adminApi.getWorkerJournal).mockResolvedValue([]);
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

    /**
     * «Е5»: the roster carries the stored code, which is an English slug for
     * every post the director typed. The second line of a row was printing it.
     */
    it('names a director-typed post in the list, and falls back for the rest', async () => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'motalnyk', label: 'Мотальник' }],
        });
        renderTab({
            workers: [
                person({ id: 1, full_name: 'Іваненко Іван', specialization: 'motalnyk' }),
                person({ id: 2, full_name: 'Петренко Петро', specialization: 'senior_welder' }),
            ],
        });

        expect(await screen.findByText('Мотальник')).toBeInTheDocument();
        expect(screen.queryByText('motalnyk')).not.toBeInTheDocument();
        // Not a dictionary row — the map compiled into the bundle answers.
        expect(screen.getByText('Старший зварник')).toBeInTheDocument();
    });

    /**
     * The one status word a live screen carries («К-N16b», owner 12.09.2026).
     *
     * A hire entered for next Monday is on this list and on no foreman's
     * roster, which read as somebody who had simply gone missing. Everybody
     * else is here because they work here, and a badge saying «Працює» sixty
     * times says nothing — so nothing is drawn for them.
     */
    it('marks a hire who has not started yet, and nobody else', async () => {
        renderTab({
            workers: [
                person({ id: 1, full_name: 'Іваненко Іван', starts_on: '2099-09-16' }),
                person({ id: 2, full_name: 'Петренко Петро' }),
            ],
        });

        const future = await screen.findByRole('button', { name: /Іваненко Іван/ });
        expect(within(future).getByText('Вийде 16.09')).toBeInTheDocument();

        const working = screen.getByRole('button', { name: /Петренко Петро/ });
        expect(within(working).queryByText(/Вийде/)).not.toBeInTheDocument();
        expect(within(working).queryByText('Працює')).not.toBeInTheDocument();
    });

    it('says nothing about a start date that has already passed', () => {
        renderTab({
            workers: [person({ id: 1, full_name: 'Іваненко Іван', starts_on: '2020-03-02' })],
        });

        expect(screen.queryByText(/Вийде/)).not.toBeInTheDocument();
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
        renderTab({ canManageSystem: true, canViewActionLogs: true });

        await user.click(screen.getByText('Петренко Петро'));

        expect(screen.getByRole('heading', { name: 'Петренко Петро' })).toBeInTheDocument();
        expect(
            within(personTabs())
                .getAllByRole('tab')
                .map((t) => t.textContent),
        ).toEqual(['Дані', 'Явка', 'Виробіток', 'Права', 'Журнал']);
    });

    it('keeps «Права» for a viewer who cannot hand any out, and hides «Журнал»', async () => {
        // «Л-2d», fix 6: «Права» is built for every reader and its panel names
        // whose right it is — a tab that was there on one card and gone on the
        // next is the «rights read differently on different screens»
        // complaint said in tabs. «Журнал» really does disappear: it is drawn
        // behind `view_action_logs`, and an empty state there would only be a
        // second copy of the same sentence.
        const user = userEvent.setup();
        renderTab({ canManageSystem: false });

        await user.click(screen.getByText('Петренко Петро'));

        expect(within(personTabs()).getByRole('tab', { name: 'Права' })).toBeInTheDocument();
        expect(within(personTabs()).queryByRole('tab', { name: 'Журнал' })).not.toBeInTheDocument();

        await user.click(within(personTabs()).getByRole('tab', { name: 'Права' }));
        expect(screen.getByText('Права цієї людини змінює не ви')).toBeInTheDocument();
    });

    it('draws the journal tab on view_action_logs, not on manage_system', async () => {
        // 24.09.2026: the three journal readers open on one right of their
        // own. The group leader holds it without manage_system; a bundle that
        // held manage_system alone would not see the tab.
        const user = userEvent.setup();
        const first = renderTab({ canManageSystem: false, canViewActionLogs: true });
        await user.click(screen.getByText('Петренко Петро'));
        expect(within(personTabs()).getByRole('tab', { name: 'Журнал' })).toBeInTheDocument();
        first.unmount();

        renderTab({ canManageSystem: true, canViewActionLogs: false });
        await user.click(screen.getByText('Петренко Петро'));
        expect(within(personTabs()).queryByRole('tab', { name: 'Журнал' })).not.toBeInTheDocument();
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
        expect(screen.queryByRole('tablist', { name: 'Про людину' })).not.toBeInTheDocument();
    });

    it('draws no «Архівувати» on the card without archive_workers', async () => {
        // It used to be drawn for anybody who could open the card and tease
        // a 403 — the owner's «дыры в безопасности» list, 28.08.2026.
        const user = userEvent.setup();
        renderTab({ canArchive: false });

        await user.click(screen.getByText('Петренко Петро'));

        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Архівувати/ })).not.toBeInTheDocument();
    });

    it('draws «Архівувати» and never «Видалити» for archive_workers', async () => {
        // «Ш-3» (the owner, 16.10.2026: «ничего не удаляется»): a person is
        // archived, never deleted.
        const user = userEvent.setup();
        renderTab({ canArchive: true });

        await user.click(screen.getByText('Петренко Петро'));

        expect(screen.getByRole('button', { name: /Архівувати/ })).toBeEnabled();
        expect(screen.queryByRole('button', { name: 'Видалити' })).not.toBeInTheDocument();
    });
});

/**
 * «Архів» used to be the lower of two Collapsibles under the roster: reaching
 * it meant scrolling past the whole staff list and the registration form, and
 * it then folded a second time under the same word. Owner, 26.08.2026:
 * «чтобы добраться до архива не нужно было листать в самый низ».
 */
describe('the sections of «Люди»', () => {
    it('names every one of them at the top, before anything is scrolled', async () => {
        renderTab();

        await waitFor(() =>
            expect(
                within(sectionTabs())
                    .getAllByRole('tab')
                    .map((t) => t.textContent),
                // «Стажування» is «Э-4»: the stages still running. The last is
                // «К-N16b»: a category of its own, beside «Архів» and never
                // inside it. No count beside either while it is empty.
            ).toEqual(['Штат3', 'Новий працівник', 'Стажування', 'Архів', 'Не пройшли стажування']),
        );
    });

    it('offers «Бейджі на A4…» only to register_workers («Т-8»)', async () => {
        const { unmount } = renderTab();
        expect(await screen.findByRole('button', { name: 'Бейджі на A4…' })).toBeInTheDocument();
        unmount();

        renderTab({ canRegister: false });
        await waitFor(() => expect(sectionTabs()).toBeInTheDocument());
        expect(screen.queryByRole('button', { name: 'Бейджі на A4…' })).toBeNull();
    });

    it('counts the failed trainees beside their own tab', async () => {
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
        // The tab is drawn before its count. The badge rides the same query the
        // panel behind it uses, so it lands a tick after the strip does, and an
        // assertion made the moment the tab exists reads the label alone.
        await waitFor(() => expect(tab).toHaveTextContent('Не пройшли стажування1'));
    });

    it('reaches the archive in one tap', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click(within(sectionTabs()).getByRole('tab', { name: /^Архів/ }));

        expect(screen.getByText('Архів працівників')).toBeInTheDocument();
        expect(screen.queryByLabelText('Пошук працівника')).not.toBeInTheDocument();
    });

    it('reaches the failed trainees in one tap, without going through the archive', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click(within(sectionTabs()).getByRole('tab', { name: /Не пройшли стажування/ }));

        expect(screen.getByText('Ті, хто не пройшов стажування')).toBeInTheDocument();
        expect(screen.queryByText('Архів працівників')).not.toBeInTheDocument();
    });

    it('offers neither list to a viewer who may not archive anybody', () => {
        renderTab({ canArchive: false });

        expect(within(sectionTabs()).queryByRole('tab', { name: /Архів/ })).not.toBeInTheDocument();
        expect(
            within(sectionTabs()).queryByRole('tab', { name: /Не пройшли стажування/ }),
        ).not.toBeInTheDocument();
        expect(adminApi.getFailedTrainees).not.toHaveBeenCalled();
    });

    it('keeps the card open after a save that worked', async () => {
        // The owner's report, 27.08.2026: the card disappears after saving.
        // The dossier hook closed itself on a successful save, which in a modal
        // is right and here deselects the person — the reader is thrown back to
        // «Оберіть людину» with no sign that the save landed at all.
        const user = userEvent.setup();
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({
            status: 'success',
            data: { rights_reset: null },
        });
        renderTab();

        await user.click(screen.getByRole('button', { name: /Петренко Петро/ }));
        await user.click(within(personTabs()).getByRole('tab', { name: 'Дані' }));
        await user.click(screen.getByRole('button', { name: /Зберегти/ }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(screen.getByRole('heading', { name: 'Петренко Петро' })).toBeInTheDocument();
        expect(screen.queryByText('Оберіть людину')).not.toBeInTheDocument();
    });

    it('has the foremen in the list like anybody else', async () => {
        // «Профілі бригадирів» (owner, 27.08.2026). A foreman holds
        // `sub_admin`, and this list is the whole roster with no role filter —
        // what used to keep HR out of his card was the authority ladder on the
        // save, not his absence from here. Pinned so a future «hide management
        // from the roster» does not quietly take the card away again.
        const user = userEvent.setup();
        const workers = [
            ...WORKERS,
            person({
                id: 4,
                full_name: 'Бражник Сергій',
                unique_code: '002',
                specialization: 'foreman',
                system_role: 'sub_admin',
            }),
        ];
        const queryClient = new QueryClient({
            defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
        });
        render(<PeopleTab {...baseProps()} workers={workers} />, {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={queryClient}>
                    <ToastProvider>
                        <ConfirmProvider>{children}</ConfirmProvider>
                    </ToastProvider>
                </QueryClientProvider>
            ),
        });

        await user.click(screen.getByRole('button', { name: /Бражник Сергій/ }));

        expect(screen.getByRole('heading', { name: 'Бражник Сергій' })).toBeInTheDocument();
        // Editable in place, and with a face: the same card everybody else gets.
        expect(within(personTabs()).getByRole('tab', { name: 'Дані' })).toBeInTheDocument();
        expect(screen.getByText(/Фон і кадр система підбирає сама/)).toBeInTheDocument();
    });

    it('comes back to the person the global search named, whatever section was open', async () => {
        const user = userEvent.setup();
        const { rerender } = renderTab();

        await user.click(within(sectionTabs()).getByRole('tab', { name: /Архів/ }));
        expect(screen.getByText('Архів працівників')).toBeInTheDocument();

        rerender(<PeopleTab {...baseProps()} focusWorkerId={3} />);

        expect(screen.getByRole('heading', { name: 'Петренко Петро' })).toBeInTheDocument();
    });
});

/**
 * «Оформлення» in the control panel. Asked for by the owner on 29.08.2026:
 * «почему в панели управления нет офіційно/неофіційно».
 *
 * The column rides on EXPORT_SALARY, so half of what these tests pin is what
 * happens when it never arrived: no badge, no field, and above all no save
 * carrying an opinion about a value this viewer was never shown.
 */
describe('how the office files a person, in «Люди»', () => {
    const FILED = [
        person({ id: 1, full_name: 'Яременко Юрій', unique_code: '003', employment_kind: null }),
        person({
            id: 2,
            full_name: 'Іваненко Іван',
            unique_code: '014',
            employment_kind: 'official',
        }),
        person({
            id: 3,
            full_name: 'Петренко Петро',
            unique_code: '027',
            employment_kind: 'trainee',
        }),
    ];

    it('names the filing on each row that has one', () => {
        renderTab({ workers: FILED });

        expect(screen.getByText('Офіційно')).toBeInTheDocument();
        expect(screen.getByText('Стажер')).toBeInTheDocument();
        // Nobody is «Неофіційно» here, and an unanswered card says nothing
        // rather than guessing — «не вказано» is HR's worklist, not a badge.
        expect(screen.queryByText('Неофіційно')).not.toBeInTheDocument();
    });

    it('says nothing about anybody when the column never reached this viewer', () => {
        // A foreman's copy of the roster has no such key at all. `undefined`
        // must not read as «не оформлений».
        renderTab();

        expect(screen.queryByText('Офіційно')).not.toBeInTheDocument();
        expect(screen.queryByText('Стажер')).not.toBeInTheDocument();
    });

    it('repeats the filing in the header of the open card, where every tab sees it', async () => {
        // «Явка», «Оплати» and «Журнал» are read with «Дані» closed, and
        // «скільки ми йому винні» is a different question for somebody the
        // plant does not employ on paper.
        const user = userEvent.setup();
        renderTab({ workers: FILED });

        await user.click(screen.getByRole('button', { name: /Петренко Петро/ }));

        const header = screen.getByRole('heading', { name: 'Петренко Петро' }).closest('header');
        expect(header).not.toBeNull();
        expect(within(header!).getByText('Стажер')).toBeInTheDocument();
    });

    it('opens the card with the filing shown and saves a change to it', async () => {
        const user = userEvent.setup();
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({
            status: 'success',
            data: { rights_reset: null },
        });
        renderTab({ workers: FILED });

        await user.click(screen.getByRole('button', { name: /Петренко Петро/ }));
        const field = screen.getByLabelText('Оформлення');
        expect(field).toHaveValue('trainee');

        await user.selectOptions(field, 'official');
        await user.click(screen.getByRole('button', { name: /Зберегти/ }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            employment_kind: 'official',
        });
    });

    it('leaves the filing out of a save that did not touch it', async () => {
        // An absent key means «не чіпати» on this endpoint. A second director
        // saving a phone number must not re-send the employment HR had just
        // corrected — nor null it out.
        const user = userEvent.setup();
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({
            status: 'success',
            data: { rights_reset: null },
        });
        renderTab({ workers: FILED });

        await user.click(screen.getByRole('button', { name: /Петренко Петро/ }));
        await user.click(screen.getByRole('button', { name: /Зберегти/ }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).not.toHaveProperty(
            'employment_kind',
        );
    });

    it('offers no «Оформлення» field on a card the column never reached', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click(screen.getByRole('button', { name: /Петренко Петро/ }));

        expect(screen.queryByLabelText('Оформлення')).not.toBeInTheDocument();
        expect(screen.getByLabelText('Посада')).toBeInTheDocument();
    });

    /**
     * A trainee post suggests «Стажер» (owner, 11.09.2026), and this card —
     * unlike the dossier modal — stays open after a save. The suggestion has
     * to end when it is filed: left standing, the next ordinary post withdrew
     * it over the stored value, and after «Оновити» the withdrawal was sent as
     * a null that erased the filing (review, 11.09.2026).
     */
    describe('and a trainee post, around a save and «Оновити»', () => {
        const SUGGESTED =
            'Посада стажерська — оформлення підставлено як «Стажер». Змініть, якщо на папері інакше.';
        const unfiled = person({
            id: 1,
            full_name: 'Яременко Юрій',
            unique_code: '003',
            employment_kind: null,
        });
        const payload = (n: number) => vi.mocked(adminApi.updateWorkerProfile).mock.calls[n]?.[1];
        type User = ReturnType<typeof userEvent.setup>;

        beforeEach(() => {
            vi.mocked(staffApi.getSpecializations).mockResolvedValue({
                posts: [
                    { value: 'solderer', label: 'Паяльщик' },
                    { value: 'trainee_solderer', label: 'Стажер паяльщик', is_trainee: true },
                ],
            });
            vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({
                status: 'success',
                data: { rights_reset: null },
            });
        });

        async function openAndPickTraineePost(user: User) {
            await user.click(screen.getByRole('button', { name: /Яременко Юрій/ }));
            // Waits for the dictionary: until it lands the current post
            // renders through the disabled fallback option.
            await user.selectOptions(
                await screen.findByDisplayValue('Паяльщик'),
                'trainee_solderer',
            );
            expect(screen.getByLabelText('Оформлення')).toHaveValue('trainee');
            expect(screen.getByText(SUGGESTED)).toBeInTheDocument();
        }

        async function saveConfirmingThePost(user: User) {
            await user.click(screen.getByRole('button', { name: /Зберегти/ }));
            await user.click(
                await screen.findByRole('button', { name: 'Застосувати права посади' }),
            );
        }

        async function refreshFromTheRoster(user: User) {
            await user.click(within(personTabs()).getByRole('tab', { name: 'Явка' }));
            await user.click(screen.getByRole('button', { name: /Оновити/ }));
            await user.click(within(personTabs()).getByRole('tab', { name: 'Дані' }));
        }

        it('files the suggestion with the save, and a later ordinary post keeps it', async () => {
            const user = userEvent.setup();
            renderTab({ workers: [unfiled] });
            await openAndPickTraineePost(user);
            await saveConfirmingThePost(user);

            expect(payload(0)).toMatchObject({ employment_kind: 'trainee' });
            // Filed now, so no longer announced as the form's own idea.
            await waitFor(() => expect(screen.queryByText(SUGGESTED)).not.toBeInTheDocument());

            await user.selectOptions(screen.getByLabelText('Посада'), 'solderer');
            expect(screen.getByLabelText('Оформлення')).toHaveValue('trainee');

            await user.click(screen.getByRole('button', { name: /Зберегти/ }));
            await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalledTimes(2));
            expect(payload(1)).not.toHaveProperty('employment_kind', null);
        });

        it('sends no null over the filing once «Оновити» has brought it back', async () => {
            const user = userEvent.setup();
            const { rerender } = renderTab({ workers: [unfiled] });
            await openAndPickTraineePost(user);
            await saveConfirmingThePost(user);
            await waitFor(() => expect(screen.queryByText(SUGGESTED)).not.toBeInTheDocument());

            // The roster comes round with what the save wrote, and «Оновити»
            // moves the card's snapshot onto it.
            const filed = {
                ...unfiled,
                specialization: 'trainee_solderer',
                employment_kind: 'trainee' as const,
            };
            rerender(<PeopleTab {...baseProps({ workers: [filed] })} />);
            await refreshFromTheRoster(user);

            await user.selectOptions(screen.getByLabelText('Посада'), 'solderer');
            expect(screen.getByLabelText('Оформлення')).toHaveValue('trainee');
            await saveConfirmingThePost(user);

            await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalledTimes(2));
            expect(payload(1)).not.toHaveProperty('employment_kind');
        });

        it('still withdraws an unsaved suggestion after «Оновити» when nothing was filed', async () => {
            // «Оновити» must not turn the form's suggestion into somebody's
            // answer: with the server still saying «не вказано», an ordinary
            // post takes it back exactly as it did before the refresh.
            const user = userEvent.setup();
            renderTab({ workers: [unfiled] });
            await openAndPickTraineePost(user);
            await refreshFromTheRoster(user);

            await user.selectOptions(screen.getByLabelText('Посада'), 'solderer');

            expect(screen.getByLabelText('Оформлення')).toHaveValue('');
            expect(screen.queryByText(SUGGESTED)).not.toBeInTheDocument();
        });

        it('gives way to a filing made elsewhere, which «Оновити» brings in', async () => {
            // Somebody filed the person while this card held its suggestion.
            // A filled field is never overwritten by one, so the refresh shows
            // what the office filed — and the mismatch line says it is allowed.
            const user = userEvent.setup();
            const { rerender } = renderTab({ workers: [unfiled] });
            await openAndPickTraineePost(user);

            rerender(
                <PeopleTab
                    {...baseProps({ workers: [{ ...unfiled, employment_kind: 'official' }] })}
                />,
            );
            await refreshFromTheRoster(user);

            expect(screen.getByLabelText('Оформлення')).toHaveValue('official');
            expect(
                screen.getByText('Посада стажерська, а оформлення — «Офіційно». Це дозволено.'),
            ).toBeInTheDocument();
        });
    });
});

/**
 * The three dates «Е6» put on the card: since when the office files somebody
 * the way it does, and the trainee POST's own beginning and end.
 *
 * They ride on EXPORT_SALARY with «Оформлення», so the same half of the
 * subject applies — a viewer the columns never reached is told nothing, and
 * absence must never read as «не стажувався».
 */
describe('the internship dates on somebody’s card', () => {
    const dated = (over: Partial<StaffMember>) =>
        person({ id: 3, full_name: 'Петренко Петро', unique_code: '027', ...over });

    const openCard = async () => {
        const user = userEvent.setup();
        await user.click(screen.getByRole('button', { name: /Петренко Петро/ }));
        return screen.getByRole('heading', { name: 'Петренко Петро' }).closest('header')!;
    };

    it('says an internship is still running when nothing has ended it', async () => {
        renderTab({
            workers: [
                dated({
                    employment_kind: null,
                    internship_started_on: '2026-08-12',
                    internship_ended_on: null,
                }),
            ],
        });

        expect(await openCard()).toHaveTextContent('Стажування: з 12.08.2026, триває');
    });

    it('gives both ends once somebody has been taken off the trainee post', async () => {
        renderTab({
            workers: [
                dated({
                    employment_kind: null,
                    internship_started_on: '2026-08-12',
                    internship_ended_on: '2026-09-02',
                }),
            ],
        });

        expect(await openCard()).toHaveTextContent('Стажування: з 12.08.2026 по 02.09.2026');
    });

    // «Э-4»: where the trial stands, counted by the server with the night's
    // own query — beside the dated line, for every viewer of the card.
    it('says «день N з M» and the marked days of a running trial', async () => {
        renderTab({
            workers: [
                dated({
                    trial: {
                        days: 3,
                        required: 5,
                        dates: ['2026-10-13', '2026-10-14', '2026-10-16'],
                        since: null,
                        extended_on: null,
                        reason: null,
                        waiting: false,
                    },
                }),
            ],
        });

        expect(await openCard()).toHaveTextContent(
            'Стажування: день 3 з 5 — відмічені 13.10, 14.10, 16.10',
        );
    });

    it('folds a running internship into the trial line — one «Стажування:», not two', async () => {
        renderTab({
            workers: [
                dated({
                    employment_kind: null,
                    internship_started_on: '2026-10-14',
                    internship_ended_on: null,
                    trial: {
                        days: 3,
                        required: 3,
                        dates: ['2026-10-14', '2026-10-15', '2026-10-16'],
                        since: null,
                        extended_on: null,
                        reason: null,
                        waiting: false,
                    },
                }),
            ],
        });

        const card = await openCard();
        expect(card).toHaveTextContent(
            'Стажування: з 14.10.2026, день 3 з 3 — відмічені 14.10, 15.10, 16.10',
        );
        expect(card.textContent?.match(/Стажування:/g)).toHaveLength(1);
    });

    it('names the extension that set the stage', async () => {
        renderTab({
            workers: [
                dated({
                    trial: {
                        days: 1,
                        required: 3,
                        dates: ['2026-10-21'],
                        since: '2026-10-17',
                        extended_on: '2026-10-20',
                        reason: 'Мало практики',
                        waiting: false,
                    },
                }),
            ],
        });

        expect(await openCard()).toHaveTextContent(
            'Стажування: день 1 з 3 — відмічені 21.10 · продовжено 20.10.2026: Мало практики',
        );
    });

    it('says nothing at all about an internship nobody ever served', async () => {
        // Almost everybody in the plant. A line reading «Стажування: —» on
        // every packer would be a field inventing a subject.
        renderTab({
            workers: [
                dated({
                    employment_kind: 'official',
                    internship_started_on: null,
                    internship_ended_on: null,
                }),
            ],
        });

        expect(await openCard()).not.toHaveTextContent('Стажування');
    });

    it('dates the filing beside the word it dates', async () => {
        renderTab({
            workers: [dated({ employment_kind: 'official', employment_kind_since: '2026-07-01' })],
        });

        const header = await openCard();
        expect(within(header).getByText('Офіційно')).toBeInTheDocument();
        expect(header).toHaveTextContent('з 01.07.2026');
    });

    it('draws no dates for a viewer the office columns never reached', async () => {
        // A foreman's copy of the roster has no such keys. `undefined` must
        // not read as «не стажувався» — see `employmentKnown`.
        renderTab();

        expect(await openCard()).not.toHaveTextContent('Стажування');
    });
});

/**
 * «Стажування закінчилось» — the office door to the questions the leads'
 * tablets put up («Е6», «Р-17»). Above the section strip on purpose: burying it in one
 * of three sections would hide it from whoever last left this panel on «Архів».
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

    it('asks the question above the sections, and keeps asking it in «Архів»', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        renderTab();

        expect(await screen.findByText('Стажування закінчилось')).toBeInTheDocument();

        await user.click(within(sectionTabs()).getByRole('tab', { name: /Архів/ }));

        expect(screen.getByText('Архів працівників')).toBeInTheDocument();
        expect(screen.getByText('Стажування закінчилось')).toBeInTheDocument();
    });

    it('asks nobody who may not put a person on a post', async () => {
        // The route is behind register_workers; drawing the question for a
        // viewer without it would only tease a 403.
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        renderTab({ canRegister: false });

        await waitFor(() => expect(screen.getByText('Оберіть людину')).toBeInTheDocument());
        expect(screen.queryByText('Стажування закінчилось')).not.toBeInTheDocument();
        expect(staffApi.getTraineePromotions).not.toHaveBeenCalled();
    });
});
