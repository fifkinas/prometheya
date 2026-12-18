import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
    act,
    fireEvent,
    render as renderBare,
    screen,
    waitFor,
    within,
} from '@testing-library/react';
import type { ReactNode } from 'react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { authApi } from '@/api/authService';
import { foremanKeys } from '@/api/queryKeys';
import type { OtherForemanMark, WorkerInfo } from '@/types';
import type { ArchiveChoice } from '@/lib/workerStatus';
import type { ShiftDayRow } from '@/api/foreman.api';
import type { BatchChoice, BatchOutcome } from './AttendanceBatch';
import AttendanceTab, { type AttendanceRecord } from './AttendanceTab';
import { LINGER_MS, useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';
import { useForemanStore } from '@/store/useForemanStore';
import { ProfileDrawerProvider } from '@/features/people/ProfileDrawerProvider';

/**
 * Every render sits inside a router: a row opens the person card by writing
 * `?person=` into the address («Р-27» pass 3), so the tab needs one even where
 * a test never taps a name. `renderTab` draws the card's drawer beside the
 * tab, inside the providers, as `App.tsx` mounts it.
 */
const render: typeof renderBare = ((ui: Parameters<typeof renderBare>[0], options?: object) =>
    renderBare(ui, { wrapper: MemoryRouter, ...options })) as typeof renderBare;

/** The card the server would send a foreman for the roster's people. */
vi.mock('@/api/people.api', () => ({
    peopleApi: {
        myProfile: vi.fn(),
        profile: vi.fn((id: number) =>
            Promise.resolve({
                person: {
                    id,
                    full_name: 'Іван Коментований',
                    photo_version: 2,
                    tab_no: 'W-5',
                    posts: ['Паяльщик'],
                    table: null,
                    foreman: null,
                    is_self: false,
                },
                badge: { available: false },
                page: false,
                today: null,
                rates: null,
                month: null,
                journal: null,
            }),
        ),
    },
}));

/**
 * The crew for the tests that run the tab through the real dashboard hook:
 * one person present, one absent. Hoisted because the mock factories below
 * are lifted above every ordinary `const` in the file.
 */
const crewFixture = vi.hoisted(() => ({
    workers: [
        {
            id: 51,
            full_name: 'Присутній Петро',
            unique_code: 'W51',
            system_role: 'worker',
            specialization: 'solderer',
            spec_order: 1,
        },
        {
            id: 52,
            full_name: 'Відсутній Іван',
            unique_code: 'W52',
            system_role: 'worker',
            specialization: 'solderer',
            spec_order: 2,
        },
    ],
    shift: {
        status: 'success',
        shift_id: 42,
        shift_status: 'draft' as const,
        attendances: [
            { worker_id: 51, is_present: true, hours: 9, minutes: 0, absence_reason: null },
            { worker_id: 52, is_present: false, hours: 0, minutes: 0, absence_reason: 'sick' },
        ],
        others_comments: [],
        work_logs: [],
    },
    /**
     * What the session check answers. «К-N11» reads the two roster switches out
     * of it, so a test says here what this account has chosen; the `beforeEach`
     * below puts both lists back on.
     */
    session: {
        status: 'success',
        ui_settings: { show_employment_tint: true, show_present: true, show_absent: true },
    },
}));

// Only the network and the writes are replaced, as in useForemanLinger.test:
// the list is derived from the React Query cache, and the cache is real.
vi.mock('@/api/foreman.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/foreman.api')>();
    return {
        ...actual,
        foremanApi: {
            ...actual.foremanApi,
            getWorkers: () => Promise.resolve(crewFixture.workers),
            getCurrentShift: () => Promise.resolve(crewFixture.shift),
            checkSession: () => Promise.resolve(crewFixture.session),
        },
    };
});
vi.mock('@/features/foreman/api/foremanMutations', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/features/foreman/api/foremanMutations')>();
    return {
        ...actual,
        useUpdateAttendanceMutation: () => ({ mutate: vi.fn() }),
        useSyncShiftMutation: () => ({ mutateAsync: vi.fn() }),
        useArchiveWorkerMutation: () => ({ mutateAsync: vi.fn() }),
        useReopenShiftMutation: () => ({ mutateAsync: vi.fn() }),
    };
});
vi.mock('idb-keyval', () => ({ get: vi.fn().mockResolvedValue(null), set: vi.fn() }));
// The one write the tab makes on its own behalf: the two roster switches go to
// the account («К-N11»). Spread rather than replaced — the cards below reach
// other parts of this module.
vi.mock('@/api/authService', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/authService')>();
    return { ...actual, authApi: { ...actual.authApi, updateUiSettings: vi.fn() } };
});

/**
 * «Р-27» pass 2: the presence switches and the post groups live in the
 * «Всі фільтри» sheet; the chip row over the list carries the trades.
 */
const openFilters = () => {
    fireEvent.click(screen.getByRole('button', { name: /^Всі фільтри/ }));
    return screen.getByRole('dialog');
};

const worker: WorkerInfo = {
    id: 5,
    unique_code: 'W-5',
    full_name: 'Іван Коментований',
    system_role: 'worker',
    specialization: 'solderer',
};

beforeEach(() => {
    // The foreman store is a module singleton, so a card one test opened is
    // still open over the next one's roster and every name is on screen twice.
    // The presence switches too: one test turning a list off must not leave
    // the next one looking at half a roster.
    useForemanStore.setState({ infoModalWorker: null, showPresent: true, showAbsent: true });
    // The account the session check answers with, and the write every tap on a
    // presence switch now makes. Reset here so one test's choice is not the
    // next one's starting roster.
    crewFixture.session.ui_settings = {
        show_employment_tint: true,
        show_present: true,
        show_absent: true,
    };
    vi.mocked(authApi.updateUiSettings).mockResolvedValue({
        show_employment_tint: true,
        show_present: true,
        show_absent: true,
    });
});

const markedRecord: AttendanceRecord = {
    isPresent: true,
    hours: 9,
    minutes: 0,
    absence_reason: null,
    comment: 'запізнився',
};

/**
 * Everything the tab reaches for: a confirm dialog for the worker card, and —
 * since «К-N11» — a query client and a toast for the two presence switches,
 * which read the account's answer and write every tap back to it.
 */
function withProviders(children: ReactNode) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
}

function renderTab(overrides: {
    attendance?: Record<number, AttendanceRecord>;
    /** The day under each name («Р-27» pass 2). */
    dayByWorker?: ReadonlyMap<number, ShiftDayRow>;
    /** «Застосувати до N людей»; absent means no checkboxes. */
    applyToMany?: (ids: number[], choice: BatchChoice) => Promise<BatchOutcome>;
    othersComments?: { worker_id: number; foreman_name: string; comment: string }[];
    onSaveComment?: (workerId: number, text: string) => void;
    /** What the presence tab holds before the post filter and the search. */
    rosterInTab?: number;
    workers?: WorkerInfo[];
    /** Ids the roster is holding in place for a moment after a mark. */
    justMarked?: number[];
    /** What each presence tab says it holds. */
    tabCounts?: { present: number; absent: number };
    /** «Зняти відмітку» («Р-5»); absent means the button is not drawn at all. */
    clearAttendance?: (workerId: number) => void;
    /** «Скинути явку» («Р-6»); absent means the button is not drawn. */
    markEverybodyPresent?: () => void;
    /** What the other foremen of the date handed in («Р-23»). */
    othersMarks?: OtherForemanMark[];
    /** «Повідомити про розбіжність» («Р-23»). */
    notifyConflict?: (workerId: number) => Promise<string>;
    /** «Ш-3», now lent to the person card's footer («Р-27» pass 3). */
    archiveWorker?: (workerId: number, reason: ArchiveChoice) => void;
}) {
    // The archive lent to the card pulls useConfirm, the two presence
    // switches pull a query and a toast, so all three providers wrap it.
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <AttendanceTab
                        me={null}
                        attendance={overrides.attendance ?? {}}
                        filteredWorkers={overrides.workers ?? [worker]}
                        rosterInTab={overrides.rosterInTab ?? 1}
                        tabCounts={overrides.tabCounts ?? { present: 1, absent: 0 }}
                        justMarked={overrides.justMarked ?? []}
                        availableSpecs={['solderer']}
                        managementSpecs={new Set<string>()}
                        othersComments={overrides.othersComments ?? []}
                        othersMarks={overrides.othersMarks}
                        notifyConflict={overrides.notifyConflict}
                        toggleAttendance={vi.fn()}
                        clearAttendance={overrides.clearAttendance}
                        markEverybodyPresent={overrides.markEverybodyPresent}
                        handleHoursChange={vi.fn()}
                        handleHoursBlur={vi.fn()}
                        handleMinutesChange={vi.fn()}
                        archiveWorker={overrides.archiveWorker ?? vi.fn()}
                        onSaveComment={overrides.onSaveComment ?? vi.fn()}
                        dayByWorker={overrides.dayByWorker}
                        applyToMany={overrides.applyToMany}
                    />
                    <ProfileDrawerProvider />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

describe('AttendanceTab comments', () => {
    it('saves the edited note through onSaveComment', async () => {
        const onSaveComment = vi.fn();
        renderTab({ attendance: { 5: markedRecord }, onSaveComment });

        await userEvent.click(screen.getByRole('button', { name: 'Коментар: Іван Коментований' }));
        const box = screen.getByLabelText('Текст коментаря');
        expect(box).toHaveValue('запізнився');

        await userEvent.clear(box);
        await userEvent.type(box, 'пішов о 15:00');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти коментар' }));

        expect(onSaveComment).toHaveBeenCalledWith(5, 'пішов о 15:00');
    });

    it('refuses a note on an unmarked worker but still shows the others', async () => {
        const onSaveComment = vi.fn();
        renderTab({
            attendance: {},
            othersComments: [{ worker_id: 5, foreman_name: 'Бригадир Два', comment: 'хворіє' }],
            onSaveComment,
        });

        await userEvent.click(screen.getByRole('button', { name: 'Коментар: Іван Коментований' }));

        // No mark, no textarea — a note attaches to a mark, never creates one.
        expect(screen.queryByLabelText('Текст коментаря')).not.toBeInTheDocument();
        expect(
            screen.getByText('Спочатку відмітьте працівника - коментар додається до відмітки.'),
        ).toBeInTheDocument();
        expect(screen.getByText('Бригадир Два:')).toBeInTheDocument();
        expect(screen.getByText('хворіє')).toBeInTheDocument();
    });
});

describe('AttendanceTab locked marks', () => {
    it('shows the lock and refuses every control on a mark the director settled', () => {
        renderTab({
            attendance: {
                5: { ...markedRecord, lockedAt: '2026-08-19T10:15:00+03:00' },
            },
        });

        expect(screen.getByText('Закріплено керівництвом')).toBeInTheDocument();
        expect(screen.getByLabelText('Годин: Іван Коментований')).toBeDisabled();
        expect(screen.getByLabelText('Хвилин: Іван Коментований')).toBeDisabled();
        expect(
            screen.getByRole('switch', { name: 'Присутність: Іван Коментований' }),
        ).toBeDisabled();
    });

    it('leaves an ordinary mark editable', () => {
        renderTab({ attendance: { 5: markedRecord } });

        expect(screen.queryByText('Закріплено керівництвом')).not.toBeInTheDocument();
        expect(screen.getByLabelText('Годин: Іван Коментований')).toBeEnabled();
        expect(
            screen.getByRole('switch', { name: 'Присутність: Іван Коментований' }),
        ).toBeEnabled();
    });
});

describe('AttendanceTab says how much of the roster it is showing', () => {
    // The post filter and the search box are both persisted to localStorage
    // and neither is visible from the list, so a person could simply not be on
    // the tablet with nothing on screen to explain it.
    it('prints the count and undoes both filters from the sheet', async () => {
        useForemanStore.setState({ activeFilters: { welder: false }, searchQuery: 'Іва' });
        renderTab({ rosterInTab: 12 });

        expect(screen.getByText(/Показано 1 з 12/)).toBeInTheDocument();
        // «Показати всіх» left the list itself on 20.09.2026 («Р-4»): the
        // counter line names every narrowing, and the way back lives beside
        // the controls that did the narrowing.
        expect(screen.queryByRole('button', { name: 'Показати всіх' })).not.toBeInTheDocument();

        await userEvent.click(await screen.findByRole('button', { name: /Всі фільтри/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Скинути фільтри' }));

        expect(useForemanStore.getState().activeFilters).toEqual({});
        expect(useForemanStore.getState().searchQuery).toBe('');
    });

    it('offers nothing to reset when the list is whole', async () => {
        useForemanStore.setState({ activeFilters: {}, searchQuery: '' });
        renderTab({ rosterInTab: 1 });

        // «Показано» is said only while something narrows the list.
        expect(screen.queryByText(/Показано/)).not.toBeInTheDocument();
        await userEvent.click(await screen.findByRole('button', { name: /Всі фільтри/ }));
        expect(screen.queryByRole('button', { name: 'Скинути фільтри' })).not.toBeInTheDocument();
    });
});

/**
 * The owner, 22.08.2026: «нужно оставить наверху но не красным».
 *
 * Management has no attendance row on an ordinary morning — nobody ticks the
 * director in — so the warning treatment fired on the same rows every day and
 * stopped meaning anything. They are still markable; they are just quiet.
 */
describe('AttendanceTab and management', () => {
    // `specialization` stays 'director': it is a job title, and since «Ж-1b» an
    // ordinary row of «Довідник посад» — never a bundle. What makes this row
    // quiet is `system_role` alone, which is the whole point of that batch:
    // the legacy list that read a post STRING as management is gone.
    const director: WorkerInfo = {
        id: 9,
        unique_code: 'W-9',
        full_name: 'Петро Керівник',
        system_role: 'super_admin',
        specialization: 'director',
        is_management: true,
    };

    it('says a manager needs no mark instead of warning about one', () => {
        renderTab({ workers: [director], rosterInTab: 1 });

        // The state chip is the presence switch since «Р-27» pass 2.
        const chip = screen.getByRole('switch', { name: 'Присутність: Петро Керівник' });
        expect(chip).toHaveTextContent('Не потребує відмітки');
        expect(chip).not.toHaveTextContent('Без відмітки');
    });

    it('still warns about an ordinary worker nobody has decided about', () => {
        renderTab({ workers: [worker], rosterInTab: 1 });

        const chip = screen.getByRole('switch', { name: 'Присутність: Іван Коментований' });
        expect(chip).toHaveTextContent('Без відмітки');
        expect(screen.queryByText('Не потребує відмітки')).not.toBeInTheDocument();
    });

    it('leaves a manager markable — the switch is the same switch', async () => {
        const toggle = vi.fn();
        render(
            withProviders(
                <AttendanceTab
                    me={null}
                    attendance={{}}
                    filteredWorkers={[director]}
                    rosterInTab={1}
                    tabCounts={{ present: 0, absent: 0 }}
                    justMarked={[]}
                    availableSpecs={['director']}
                    managementSpecs={new Set(['director'])}
                    othersComments={[]}
                    toggleAttendance={toggle}
                    handleHoursChange={vi.fn()}
                    handleHoursBlur={vi.fn()}
                    handleMinutesChange={vi.fn()}
                    archiveWorker={vi.fn()}
                    onSaveComment={vi.fn()}
                />,
            ),
        );

        await userEvent.click(screen.getByRole('switch', { name: /Петро Керівник/ }));
        expect(toggle).toHaveBeenCalledWith(9);
    });
});

/**
 * The confirmation the tabs used to swallow.
 *
 * «Вкладки оставить» (the owner, 22.08.2026) means a marked row belongs on the
 * other tab — so it vanished the instant the switch was flipped. The row now
 * holds its place, lit up, for a moment first; `justMarked` is how the hook
 * says which row that is, and the counters on the tabs move immediately.
 *
 * The border is asserted by class, unusually for this suite, because here the
 * class IS the rule: there is nothing else on the row to read, and «не красным»
 * was a complaint about exactly this.
 */
describe('AttendanceTab confirms the row that was just marked', () => {
    const mate: WorkerInfo = {
        id: 7,
        unique_code: 'W-7',
        full_name: 'Сусід Петро',
        system_role: 'worker',
        specialization: 'solderer',
    };

    const rowsOf = (container: HTMLElement) =>
        Array.from(container.querySelectorAll<HTMLElement>('div.pb-12 > div'));

    it('lights up the one row and leaves its neighbour alone', () => {
        const { container } = renderTab({
            workers: [worker, mate],
            attendance: { 5: markedRecord },
            rosterInTab: 2,
            justMarked: [5],
        });

        const rows = rowsOf(container);
        expect(rows).toHaveLength(2);
        expect(rows[0]?.className).toContain('border-accent');
        expect(rows[1]?.className).not.toContain('border-accent');
    });

    it('nothing is lit when nothing has just been marked', () => {
        const { container } = renderTab({
            workers: [worker],
            attendance: { 5: markedRecord },
            rosterInTab: 1,
        });

        expect(rowsOf(container)[0]?.className).not.toContain('border-accent');
    });

    it('the highlight outranks the «не відмічено» warning', () => {
        // The row was unmarked a moment ago and has just been decided about:
        // for that moment its own news matters more than the warning it is
        // about to stop deserving anyway.
        const { container } = renderTab({ workers: [worker], rosterInTab: 1, justMarked: [5] });

        const row = rowsOf(container)[0];
        expect(row?.className).toContain('border-accent');
        expect(row?.className).not.toContain('border-warning');
    });

    it('each presence switch carries its own count', () => {
        renderTab({ workers: [worker], rosterInTab: 1, tabCounts: { present: 12, absent: 3 } });

        const sheet = openFilters();
        expect(within(sheet).getByRole('switch', { name: 'Присутні 12' })).toBeChecked();
        expect(within(sheet).getByRole('switch', { name: 'Відсутні 3' })).toBeChecked();
    });
});

/**
 * The owner, 28.08.2026: «кнопка керівництво и комплектувальники нерабочие».
 *
 * A group holding none of the roster's posts renders in the same grey as one
 * the foreman has switched off, and its tap is swallowed silently
 * (`toggleCategory` returns early). The two states are indistinguishable, so a
 * chip that CANNOT do anything looks exactly like one that is merely off — and
 * the plant reads it as broken. «Комплектувальники» is the standing case: the
 * group is the single post `assembler`, which nobody on the shop floor holds.
 */
describe('AttendanceTab post-group chips', () => {
    // What the plant's own roster looks like: management by bundle, two trades,
    // and not one `assembler` among the sixty-four (prod, 28.08.2026).
    const PROD_SPECS = [
        'director',
        'group_leader',
        'senior_solderer',
        'shift_supervisor',
        'solderer',
        'welder',
        'handyman',
        'trainee',
    ];
    const PROD_MANAGEMENT = new Set([
        'director',
        'group_leader',
        'senior_solderer',
        'shift_supervisor',
    ]);

    const renderChips = (
        specs: string[] = PROD_SPECS,
        management: Set<string> = PROD_MANAGEMENT,
        tradeOfSpec?: ReadonlyMap<string, string>,
    ) => {
        useForemanStore.setState({ activeFilters: {}, searchQuery: '' });
        const view = render(
            withProviders(
                <AttendanceTab
                    me={null}
                    attendance={{}}
                    filteredWorkers={[worker]}
                    rosterInTab={1}
                    tabCounts={{ present: 1, absent: 0 }}
                    justMarked={[]}
                    availableSpecs={specs}
                    managementSpecs={management}
                    tradeOfSpec={tradeOfSpec}
                    othersComments={[]}
                    toggleAttendance={vi.fn()}
                    handleHoursChange={vi.fn()}
                    handleHoursBlur={vi.fn()}
                    handleMinutesChange={vi.fn()}
                    archiveWorker={vi.fn()}
                    onSaveComment={vi.fn()}
                />,
            ),
        );
        // The groups are in the sheet since «Р-27» pass 2.
        openFilters();
        return view;
    };

    it('draws no chip for a group nobody on the roster belongs to', () => {
        renderChips();

        expect(screen.queryByRole('button', { name: 'Комплектувальники' })).not.toBeInTheDocument();
    });

    it('keeps the groups that do hold somebody, and lets them be switched off', async () => {
        renderChips();

        const management = screen.getByRole('button', { name: 'Керівництво' });
        expect(management).toHaveAttribute('aria-pressed', 'true');

        await userEvent.click(management);

        expect(management).toHaveAttribute('aria-pressed', 'false');
        // Every post in the group, not only the one that answered for it.
        expect(useForemanStore.getState().activeFilters).toMatchObject({
            director: false,
            group_leader: false,
            senior_solderer: false,
            shift_supervisor: false,
        });
    });

    /**
     * «Х-5» (07.10.2026): the owner's «старший пайщик видит только всех пайщиков и все, ни больше, ни меньше».
     * The chips are drawn from the people the server sends, so the rule is
     * the roster's and these pin that the sheet adds nothing to it — no
     * «Керівництво» to switch on, no other trade to reach for.
     */
    it('offers a senior solderer no management and no other trade', () => {
        // The trainee's group is the server's (`trade_group`), as on the tablet.
        renderChips(
            ['solderer', 'connector_solderer', 'trainee_solderer'],
            new Set(),
            new Map([['trainee_solderer', 'solderer']]),
        );

        expect(screen.queryByRole('button', { name: 'Керівництво' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Зварники' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Інші' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Паяльщики' })).toBeInTheDocument();
    });

    it('offers the group leader neither management nor the two led trades', () => {
        renderChips(['handyman', 'feeder', 'preparator', 'trainee'], new Set());

        expect(screen.queryByRole('button', { name: 'Керівництво' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Паяльщики' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Зварники' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Інші' })).toBeInTheDocument();
    });
});

describe('AttendanceTab says which emptiness this is', () => {
    /**
     * One line, «Співробітників не знайдено», was shown to three unrelated
     * situations: a filter is holding people back, everybody is on the other
     * presence tab, or nobody has been registered at all. The next step is
     * different in each, so the words are too (C-15).
     */
    const noFilters = () =>
        useForemanStore.setState({
            activeFilters: {},
            searchQuery: '',
            showPresent: true,
            showAbsent: true,
        });

    it('blames the filter when the filter is what is hiding people', () => {
        useForemanStore.setState({
            activeFilters: { welder: false },
            searchQuery: 'Мельник',
            showPresent: true,
        });
        renderTab({ workers: [], rosterInTab: 12, tabCounts: { present: 12, absent: 0 } });

        expect(screen.getByText('Нікого не знайдено')).toBeInTheDocument();
        // The one place the reset is still offered on the list itself: the
        // roster is empty here, so the control competes with nobody's name
        // («Р-4»).
        expect(screen.getAllByRole('button', { name: 'Скинути фільтри' })).toHaveLength(1);
    });

    it('sends a foreman to «Штат» when nobody has been registered yet', () => {
        noFilters();
        renderTab({ workers: [], rosterInTab: 0, tabCounts: { present: 0, absent: 0 } });

        expect(screen.getByText('Бригади ще немає')).toBeInTheDocument();
        expect(screen.getByText(/вкладку «Штат»/)).toBeInTheDocument();
    });

    it('points at the list that is switched off when that is where everybody is', async () => {
        useForemanStore.setState({
            activeFilters: {},
            searchQuery: '',
            showPresent: true,
            showAbsent: false,
        });
        renderTab({ workers: [], rosterInTab: 0, tabCounts: { present: 0, absent: 3 } });

        expect(screen.getByText('Присутніх поки немає')).toBeInTheDocument();
        expect(screen.getByText(/Усі 3 у списку «Відсутні», а його вимкнено/)).toBeInTheDocument();

        // Turns the other list on rather than swapping to it: both on is
        // the way to everybody.
        await userEvent.click(screen.getByRole('button', { name: 'Увімкнути «Відсутні»' }));
        expect(useForemanStore.getState().showPresent).toBe(true);
        expect(useForemanStore.getState().showAbsent).toBe(true);
    });

    it('says both lists are off, and how to get people back', () => {
        useForemanStore.setState({
            activeFilters: {},
            searchQuery: '',
            showPresent: false,
            showAbsent: false,
        });
        renderTab({ workers: [], rosterInTab: 0, tabCounts: { present: 4, absent: 2 } });

        expect(screen.getByText('Обидва списки вимкнено')).toBeInTheDocument();
        expect(
            screen.getByText('Увімкніть «Присутні» або «Відсутні», щоб побачити людей.'),
        ).toBeInTheDocument();
    });

    it('has nothing to point at when the absent tab is the empty one', () => {
        useForemanStore.setState({
            activeFilters: {},
            searchQuery: '',
            showPresent: false,
            showAbsent: true,
        });
        renderTab({ workers: [], rosterInTab: 0, tabCounts: { present: 4, absent: 0 } });

        expect(screen.getByText('Відсутніх немає')).toBeInTheDocument();
        expect(screen.getByText('Усі 4 відмічені як присутні.')).toBeInTheDocument();
    });
});

/**
 * The owner, 11.09.2026: foremen want to see the absent people too. The
 * single-select «Присутні / Відсутні» strip became two switches, both on by
 * default — so these run the tab through the real dashboard hook, where the
 * lists are actually filtered, rather than through a hand-made roster.
 */
describe('AttendanceTab presence switches', () => {
    function DashboardAttendance() {
        const { state, computed, actions } = useForemanDashboard({ foremanCode: 'F1' });
        return (
            <AttendanceTab
                attendance={state.attendance}
                me={computed.me}
                filteredWorkers={computed.filteredWorkers}
                rosterInTab={computed.rosterInTab}
                tabCounts={computed.tabCounts}
                justMarked={computed.justMarked}
                availableSpecs={computed.availableSpecs}
                managementSpecs={computed.managementSpecs}
                othersComments={computed.othersComments}
                toggleAttendance={actions.toggleAttendance}
                handleHoursChange={actions.handleHoursChange}
                handleHoursBlur={actions.handleHoursBlur}
                handleMinutesChange={actions.handleMinutesChange}
                archiveWorker={actions.archiveWorker}
                onSaveComment={actions.saveComment}
            />
        );
    }

    function renderThroughDashboard() {
        const queryClient = new QueryClient({
            // Seeded and frozen, as in useForemanLinger.test: a refetch would
            // land on top of the mark these tests make.
            defaultOptions: {
                queries: { retry: false, staleTime: Infinity, refetchOnMount: false },
            },
        });
        queryClient.setQueryData(foremanKeys.workers(), crewFixture.workers);
        queryClient.setQueryData(foremanKeys.currentShift(), crewFixture.shift);
        return render(
            <QueryClientProvider client={queryClient}>
                <ToastProvider>
                    <ConfirmProvider>
                        <DashboardAttendance />
                    </ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>,
        );
    }

    beforeEach(() => {
        vi.useFakeTimers();
        useForemanStore.setState({
            activeFilters: {},
            searchQuery: '',
            showPresent: true,
            showAbsent: true,
        });
    });

    afterEach(() => {
        vi.useRealTimers();
    });

    it('lists everybody with both switches on, which is where it starts', () => {
        renderThroughDashboard();

        const sheet = openFilters();
        expect(within(sheet).getByRole('switch', { name: 'Присутні 1' })).toBeChecked();
        expect(within(sheet).getByRole('switch', { name: 'Відсутні 1' })).toBeChecked();
        expect(screen.getByText('Присутній Петро')).toBeInTheDocument();
        expect(screen.getByText('Відсутній Іван')).toBeInTheDocument();
    });

    it('turning one list off takes only its people away', () => {
        renderThroughDashboard();

        fireEvent.click(within(openFilters()).getByRole('switch', { name: 'Відсутні 1' }));

        expect(screen.queryByText('Відсутній Іван')).not.toBeInTheDocument();
        expect(screen.getByText('Присутній Петро')).toBeInTheDocument();
    });

    it('with both off, lists nobody and says how to get people back', () => {
        renderThroughDashboard();

        const sheet = openFilters();
        fireEvent.click(within(sheet).getByRole('switch', { name: 'Присутні 1' }));
        fireEvent.click(within(sheet).getByRole('switch', { name: 'Відсутні 1' }));

        expect(screen.queryByText('Присутній Петро')).not.toBeInTheDocument();
        expect(screen.getByText('Обидва списки вимкнено')).toBeInTheDocument();
        expect(
            screen.getByText('Увімкніть «Присутні» або «Відсутні», щоб побачити людей.'),
        ).toBeInTheDocument();
    });

    const petrosSwitch = () => screen.getByRole('switch', { name: 'Присутність: Присутній Петро' });
    // The row itself: the name sits in the card button, and the nearest
    // rounded div above it is the row whose border says «just marked».
    const petrosRow = () => screen.getByText('Присутній Петро').closest('div.rounded-md');
    const LIT = 'border-accent bg-accent/10';

    it('keeps a row just marked absent after the linger, while both lists are on', () => {
        renderThroughDashboard();

        fireEvent.click(petrosSwitch());
        // Lit while it lingers — so that the checks below are about AFTER it,
        // when the linger is no longer what holds the row on the list.
        expect(petrosRow()?.className).toContain(LIT);
        act(() => {
            vi.advanceTimersByTime(LINGER_MS);
        });

        expect(petrosRow()?.className).not.toContain(LIT);
        // Marked — and still listed, because «Відсутні» is on as well.
        expect(petrosSwitch()).not.toBeChecked();
        expect(screen.getByText('Присутній Петро')).toBeInTheDocument();
        expect(within(openFilters()).getByRole('switch', { name: 'Відсутні 2' })).toBeChecked();
    });

    it('takes a row just marked absent away once the linger ends, with «Відсутні» off', () => {
        // The control for the test above: the same tap, the same wait, and the
        // one difference is the switch — so the switch is what keeps the row.
        useForemanStore.setState({ showAbsent: false });
        renderThroughDashboard();

        fireEvent.click(petrosSwitch());
        expect(screen.getByText('Присутній Петро')).toBeInTheDocument();
        act(() => {
            vi.advanceTimersByTime(LINGER_MS);
        });

        expect(screen.queryByText('Присутній Петро')).not.toBeInTheDocument();
    });
});

/**
 * The face in the row.
 *
 * It sits INSIDE the card button that was already there, not beside it. The
 * five zones this row carries need about 330px of the ~366px a 360px phone
 * gives them, so a sixth would take the width from the name — the only reason
 * the screen exists (docs/frontend.md, «Responsive contract»).
 */
describe('AttendanceTab shows who is who', () => {
    const withPhoto: WorkerInfo = { ...worker, id: 5, photo_version: 2 };

    const cardButton = () =>
        screen.getByRole('button', { name: /Картка працівника: Іван Коментований/ });

    it('draws the photograph inside the card button, adding no width to the row', () => {
        renderTab({ workers: [withPhoto] });

        expect(cardButton().querySelector('img')).toHaveAttribute(
            'src',
            '/api/v1/workers/5/photo?size=thumb&v=2',
        );
    });

    it('draws initials for somebody with no photograph', () => {
        renderTab({ workers: [worker] });

        expect(cardButton().querySelector('img')).toBeNull();
        expect(cardButton()).toHaveTextContent('ІК');
    });

    it('leaves the roster counter alone', () => {
        renderTab({ workers: [withPhoto], rosterInTab: 12 });

        // The counter is how a foreman knows a filter is hiding people. A
        // change to the row must not disturb it.
        expect(screen.getByText(/Показано 1 з 12/)).toBeInTheDocument();
    });

    it('opens that person’s card when the face is tapped', async () => {
        renderTab({ workers: [withPhoto] });

        await userEvent.click(cardButton());

        // The drawer («Р-27» pass 3), with the big photograph, not the row's
        // thumbnail.
        const card = await screen.findByRole('dialog', {
            name: 'Картка людини: Іван Коментований',
        });
        expect(within(card).getByText(/табельний № W-5/)).toBeInTheDocument();
        expect(
            card.querySelector('img[src="/api/v1/workers/5/photo?size=full&v=2"]'),
        ).not.toBeNull();
    });
});

/**
 * «Архівувати» moved with the card («Р-27» pass 3): the tablet's own card
 * carried it, the drawer replaced that card, and «Явка» lends the act to the
 * drawer's footer. «Ш-3»: an archive with a reason, never a hard delete.
 */
describe('AttendanceTab lends the archive to the person card', () => {
    const openCard = async () => {
        await userEvent.click(screen.getByText('Іван Коментований'));
        return screen.findByRole('dialog', { name: 'Картка людини: Іван Коментований' });
    };

    it('offers the archive in the card and no hard delete', async () => {
        renderTab({ workers: [worker] });

        const card = await openCard();

        expect(within(card).getByRole('button', { name: /Архівувати/ })).toBeInTheDocument();
        expect(within(card).queryByRole('button', { name: /Видалити/ })).not.toBeInTheDocument();
    });

    it('archives a leaver, promising the payroll number stays, and closes the card', async () => {
        const archive = vi.fn();
        renderTab({ workers: [worker], archiveWorker: archive });

        const card = await openCard();
        await userEvent.click(within(card).getByRole('button', { name: /Архівувати/ }));
        expect(await screen.findByText(/W-5 лишається закріпленим/)).toBeInTheDocument();
        const dialog = screen.getByRole('dialog', { name: 'Архівувати Іван Коментований?' });
        await userEvent.click(within(dialog).getByRole('button', { name: 'Архівувати' }));

        expect(archive).toHaveBeenCalledWith(5, 'dismissed');
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    });

    it('does nothing at all when the dialog is dismissed', async () => {
        const archive = vi.fn();
        renderTab({ workers: [worker], archiveWorker: archive });

        const card = await openCard();
        await userEvent.click(within(card).getByRole('button', { name: /Архівувати/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(archive).not.toHaveBeenCalled();
        expect(
            screen.getByRole('dialog', { name: 'Картка людини: Іван Коментований' }),
        ).toBeInTheDocument();
    });
});

/**
 * Where the row can be tapped.
 *
 * The owner, 28.08.2026: the whole left of the row, face through post, should
 * be one target that opens the card, and the toggle should take a finger
 * anywhere near it. What comes after the seam keeps its own actions.
 */
describe('AttendanceTab row targets', () => {
    it('opens the card from the name, not only from the face', async () => {
        renderTab({ workers: [worker] });

        await userEvent.click(screen.getByText('Іван Коментований'));

        expect(
            await screen.findByRole('dialog', { name: 'Картка людини: Іван Коментований' }),
        ).toBeInTheDocument();
    });

    it('opens the card from the post badge too', async () => {
        renderTab({ workers: [worker] });

        await userEvent.click(screen.getByText('Паяльщик'));

        expect(
            await screen.findByRole('dialog', { name: 'Картка людини: Іван Коментований' }),
        ).toBeInTheDocument();
    });

    it('keeps the note a control of its own on the other side of the seam', async () => {
        renderTab({ workers: [worker], attendance: { 5: markedRecord } });

        const note = screen.getByRole('button', { name: 'Коментар: Іван Коментований' });
        expect(cardButtonOf('Іван Коментований')).not.toContainElement(note);

        await userEvent.click(note);

        expect(await screen.findByLabelText('Текст коментаря')).toBeInTheDocument();
    });

    it('gives the state chip a whole glove-sized target', () => {
        renderTab({ workers: [worker] });

        // The chip is the switch since «Р-27» pass 2, and it is 44 tall like
        // every other control in the row.
        const chip = screen.getByRole('switch', { name: /Присутність: Іван Коментований/ });
        expect(chip.className).toContain('min-h-11');
    });
});

function cardButtonOf(name: string) {
    return screen.getByRole('button', { name: new RegExp(`Картка працівника: ${name}`) });
}

/**
 * The two switches belong to the account, not to the tablet («К-N11», owner
 * 11.09.2026).
 *
 * A shared bench tablet used to open on whatever the last foreman had switched
 * off, and a reload undid what this one had just chosen. The store is still the
 * working copy — the roster filters on it at every tap — so what these pin is
 * the two ends of the wire: the tab starts from the account's answer, and a tap
 * is written back the moment it happens.
 */
describe('AttendanceTab presence switches follow the account', () => {
    it('starts from the lists this person left switched on', async () => {
        crewFixture.session.ui_settings = {
            show_employment_tint: true,
            show_present: true,
            show_absent: false,
        };
        renderTab({});

        await waitFor(() => expect(useForemanStore.getState().showAbsent).toBe(false));
        expect(within(openFilters()).getByRole('switch', { name: /Відсутні/ })).not.toBeChecked();
    });

    it('saves a switch to the account the moment it is tapped', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.updateUiSettings).mockResolvedValue({
            show_employment_tint: true,
            show_present: true,
            show_absent: false,
        });
        renderTab({});

        await user.click(within(openFilters()).getByRole('switch', { name: /Відсутні/ }));

        // Only the switch that moved: the tab draws two and «не чіпати» is what
        // an absent key means to the server.
        await waitFor(() =>
            expect(authApi.updateUiSettings).toHaveBeenCalledWith({ show_absent: false }),
        );
        expect(useForemanStore.getState().showAbsent).toBe(false);
    });

    it('puts the switch back when the server refuses to save it', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.updateUiSettings).mockRejectedValue(new Error('Сервер не відповідає'));
        renderTab({});

        await user.click(within(openFilters()).getByRole('switch', { name: /Відсутні/ }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Сервер не відповідає');
        await waitFor(() => expect(useForemanStore.getState().showAbsent).toBe(true));
    });
});

/**
 * «Л-3»: the roster comes first on a phone.
 *
 * The 240px filter rail stacked above the list cost about 260px of a 640px
 * screen, so the morning's first name began after a scroll. Below `md` the
 * rail is hidden and the same controls are drawn inside the bottom sheet that
 * already existed for the post chips — one set of state, two places to reach
 * it. jsdom evaluates no media query, so what can be pinned here is the class
 * that decides the width and the wire the controls are on; the widths
 * themselves are the live pass at 360/390/768/1280.
 */
describe('AttendanceTab moves its filters to the thumb', () => {
    /**
     * The account's answer as well as the store: `useAttendanceVisibility`
     * seeds the store from the session check once it lands, so a test that
     * only set the store would have its switch turned back on under it the
     * moment the query resolved.
     */
    const listsOff = (present: boolean, absent: boolean) => {
        useForemanStore.setState({ showPresent: present, showAbsent: absent });
        crewFixture.session.ui_settings = {
            show_employment_tint: true,
            show_present: present,
            show_absent: absent,
        };
    };

    const openSheet = async () => {
        await userEvent.click(screen.getByRole('button', { name: 'Всі фільтри' }));
        return screen.getByRole('dialog');
    };

    it('draws one chip row at every width, «Всі фільтри» last', () => {
        renderTab({});

        const row = screen.getByRole('group', { name: 'Фільтр' });
        expect(row.className).not.toContain('hidden');
        const chips = within(row).getAllByRole('button');
        expect(chips.at(-1)).toHaveAccessibleName('Всі фільтри');
        // One way into the sheet, not a second one beside the search box.
        expect(screen.getAllByRole('button', { name: /Всі фільтри/ })).toHaveLength(1);
    });

    it('draws the presence switches and the post groups inside the sheet, at every width', async () => {
        renderTab({});

        const sheet = await openSheet();
        expect(within(sheet).getByRole('switch', { name: /^Присутні \d+$/ })).toBeInTheDocument();
        expect(within(sheet).getByRole('switch', { name: /^Відсутні \d+$/ })).toBeInTheDocument();
        expect(within(sheet).getByRole('button', { name: 'Паяльщики' })).toBeInTheDocument();
        // The chip row no longer carries them, so the sheet hides them nowhere.
        expect(within(sheet).getByText('Статус').parentElement!.className).not.toContain(
            'md:hidden',
        );
        expect(within(sheet).getByText('Групи посад').parentElement!.className).not.toContain(
            'md:hidden',
        );
    });

    it('writes the sheet\u2019s switch to the same account the rail writes to', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.updateUiSettings).mockResolvedValue({
            show_employment_tint: true,
            show_present: true,
            show_absent: false,
        });
        renderTab({});

        const sheet = await openSheet();
        await user.click(within(sheet).getByRole('switch', { name: /^Відсутні/ }));

        await waitFor(() =>
            expect(authApi.updateUiSettings).toHaveBeenCalledWith({ show_absent: false }),
        );
        expect(useForemanStore.getState().showAbsent).toBe(false);
    });

    it('counts an off group and an off list as two on the badge', async () => {
        useForemanStore.setState({ activeFilters: { solderer: false } });
        listsOff(true, false);
        renderTab({});

        expect(
            await screen.findByRole('button', { name: 'Всі фільтри, увімкнено: 2' }),
        ).toBeInTheDocument();
    });

    it('shows no badge when nothing is holding anybody back', () => {
        useForemanStore.setState({ activeFilters: {}, searchQuery: '' });
        renderTab({});

        // The plain name, and no count: a badge reading «0» is a filter that
        // is not on, announced as though it were.
        expect(screen.getByRole('button', { name: 'Всі фільтри' })).toBeInTheDocument();
    });

    it('names an off list in the counter line, the way it names a filter', async () => {
        useForemanStore.setState({ activeFilters: {}, searchQuery: '' });
        listsOff(true, false);
        renderTab({ rosterInTab: 1, tabCounts: { present: 1, absent: 3 } });

        expect(await screen.findByText(/список «Відсутні» вимкнено/)).toBeInTheDocument();
    });

    it('turns both lists back on from the sheet', async () => {
        useForemanStore.setState({ activeFilters: { welder: false } });
        listsOff(true, false);
        vi.mocked(authApi.updateUiSettings).mockResolvedValue({
            show_employment_tint: true,
            show_present: true,
            show_absent: true,
        });
        renderTab({ rosterInTab: 1, tabCounts: { present: 1, absent: 3 } });

        // The seeding write of this very mount is already on the counter, and
        // nothing in this file clears it between tests.
        vi.mocked(authApi.updateUiSettings).mockClear();
        await userEvent.click(await screen.findByRole('button', { name: /Всі фільтри/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Скинути фільтри' }));

        expect(useForemanStore.getState().activeFilters).toEqual({});
        await waitFor(() => expect(useForemanStore.getState().showAbsent).toBe(true));
        // Only the switch that was off: an absent key is «не чіпати» to the
        // server, and «Присутні» was never turned off.
        expect(authApi.updateUiSettings).toHaveBeenCalledWith({ show_absent: true });
        expect(authApi.updateUiSettings).toHaveBeenCalledTimes(1);
    });

    it('offers the way to the switches when both lists are off', async () => {
        useForemanStore.setState({ activeFilters: {}, searchQuery: '' });
        listsOff(false, false);
        renderTab({ workers: [], rosterInTab: 0, tabCounts: { present: 4, absent: 2 } });

        expect(screen.getByText('Обидва списки вимкнено')).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Відкрити фільтри' }));

        expect(screen.getByRole('dialog')).toBeInTheDocument();
    });
});

/**
 * «Зняти відмітку» («Р-5», owner 20.09.2026).
 *
 * The switch flips present against absent and every write path upserts, so a
 * person marked by mistake could only be recorded as an absence — a different
 * fact, and one payroll pays out. «Не відмічено» is a state this list already
 * draws; until now nothing could put anybody back into it.
 */
describe('AttendanceTab lets a mark be taken off', () => {
    it('offers it on a marked row and calls back with the person', async () => {
        const clear = vi.fn();
        renderTab({ attendance: { 5: markedRecord }, clearAttendance: clear });

        await userEvent.click(
            screen.getByRole('button', { name: 'Зняти відмітку: Іван Коментований' }),
        );

        expect(clear).toHaveBeenCalledWith(5);
    });

    it('offers nothing on a row nobody has marked', () => {
        renderTab({ attendance: {}, clearAttendance: vi.fn() });

        expect(
            screen.queryByRole('button', { name: 'Зняти відмітку: Іван Коментований' }),
        ).not.toBeInTheDocument();
    });

    it('offers nothing on a mark the director settled', () => {
        renderTab({
            attendance: { 5: { ...markedRecord, lockedAt: '2026-09-24T06:00:00+03:00' } },
            clearAttendance: vi.fn(),
        });

        expect(
            screen.queryByRole('button', { name: 'Зняти відмітку: Іван Коментований' }),
        ).not.toBeInTheDocument();
    });

    it('draws no button at all where the screen cannot clear a mark', () => {
        // The read-only shift view and the older callers pass no handler.
        renderTab({ attendance: { 5: markedRecord } });

        expect(
            screen.queryByRole('button', { name: 'Зняти відмітку: Іван Коментований' }),
        ).not.toBeInTheDocument();
    });
});

/**
 * «Скинути явку» («Р-6», owner 20.09.2026): the ordinary morning in one tap.
 *
 * It sits on the counter line because it is about the whole roster, which is
 * what that line is about; the switches below stay about one person each.
 */
describe('AttendanceTab offers the whole roster in one tap', () => {
    it('calls back when the button is pressed', async () => {
        const reset = vi.fn();
        renderTab({ markEverybodyPresent: reset });

        await userEvent.click(screen.getByRole('button', { name: 'Скинути явку' }));

        expect(reset).toHaveBeenCalledTimes(1);
    });

    it('draws nothing where the screen cannot reset a day', () => {
        renderTab({});

        expect(screen.queryByRole('button', { name: 'Скинути явку' })).not.toBeInTheDocument();
    });
});

/**
 * «{бригадир} відмітив(ла) інакше» («Р-23», 25.09.2026). The second foreman of
 * a date sees on the row what the first one handed in, only while the row's
 * own draft says something else, and can tell them now instead of at 17:00.
 */
describe('AttendanceTab says when another foreman handed in something else', () => {
    const handedIn: OtherForemanMark = {
        worker_id: 5,
        foreman_name: 'Бригадир Здав',
        shift_status: 'closed',
        is_present: false,
        hours: 0,
        minutes: 0,
        absence_reason: 'sick',
    };

    it('draws the line on a difference and says whose mark it is', () => {
        renderTab({ attendance: { 5: markedRecord }, othersMarks: [handedIn] });

        expect(screen.getByText(/інакше: відсутній, лікарняний/)).toBeInTheDocument();
        expect(screen.getByText('Бригадир Здав')).toBeInTheDocument();
    });

    it('draws nothing while the draft agrees', () => {
        renderTab({
            attendance: { 5: markedRecord },
            othersMarks: [
                { ...handedIn, is_present: true, hours: 9, minutes: 0, absence_reason: null },
            ],
        });

        expect(screen.queryByText(/інакше:/)).not.toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: /Повідомити про розбіжність/ }),
        ).not.toBeInTheDocument();
    });

    it('compares nothing on a row nobody has marked yet', () => {
        renderTab({ attendance: {}, othersMarks: [handedIn] });

        expect(screen.queryByText(/інакше:/)).not.toBeInTheDocument();
    });

    it('reads hours as the server does: an absence carries none', () => {
        renderTab({
            attendance: {
                5: { ...markedRecord, isPresent: false, hours: 0, absence_reason: 'sick' },
            },
            othersMarks: [{ ...handedIn, hours: 9 }],
        });

        expect(screen.queryByText(/інакше:/)).not.toBeInTheDocument();
    });

    it('tells the other foreman and shows the answer where the button was', async () => {
        const notifyConflict = vi.fn().mockResolvedValue('Повідомлено: Бригадир Здав.');
        renderTab({ attendance: { 5: markedRecord }, othersMarks: [handedIn], notifyConflict });

        await userEvent.click(
            screen.getByRole('button', {
                name: 'Повідомити про розбіжність щодо Іван Коментований',
            }),
        );

        expect(notifyConflict).toHaveBeenCalledWith(5);
        expect(await screen.findByRole('status')).toHaveTextContent('Повідомлено: Бригадир Здав.');
        expect(
            screen.queryByRole('button', { name: /Повідомити про розбіжність/ }),
        ).not.toBeInTheDocument();
    });

    it('says the refusal in place and keeps the button', async () => {
        const notifyConflict = vi
            .fn()
            .mockRejectedValue(new Error('Про цю розбіжність уже повідомлено 3 хв тому'));
        renderTab({ attendance: { 5: markedRecord }, othersMarks: [handedIn], notifyConflict });

        await userEvent.click(screen.getByRole('button', { name: /Повідомити про розбіжність/ }));

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Про цю розбіжність уже повідомлено 3 хв тому',
        );
        expect(screen.getByRole('button', { name: /Повідомити про розбіжність/ })).toBeEnabled();
    });
});

/** «Э-4»: «3 з 5» on a trainee's row, by the night's own count. */
describe('AttendanceTab shows where a trial stands', () => {
    it('draws «3 з 5» beside a trainee and says it to a screen reader', () => {
        renderTab({ workers: [{ ...worker, trial_days: 3, trial_required: 5 }] });

        expect(screen.getByText('3 з 5')).toBeInTheDocument();
        expect(
            screen.getByRole('button', {
                name: /Картка працівника: Іван Коментований.*стажування 3 з 5/,
            }),
        ).toBeInTheDocument();
    });

    it('draws nothing for somebody off a trainee post', () => {
        renderTab({ workers: [{ ...worker, trial_days: null, trial_required: null }] });

        // Scoped to the card: the summary above the list says «0 з 1» too.
        expect(cardButtonOf('Іван Коментований')).not.toHaveTextContent(/\d+ з \d+/);
    });
});

/**
 * «Р-27» pass 2, S4: the day under each name, the groups by post, and one
 * state for everybody ticked.
 */
describe('AttendanceTab after «Р-27» pass 2', () => {
    const welder: WorkerInfo = {
        id: 8,
        unique_code: 'W-8',
        full_name: 'Бондаренко Ігор',
        system_role: 'worker',
        specialization: 'welder',
    };
    const DAY = new Map<number, ShiftDayRow>([
        [
            8,
            {
                worker_id: 8,
                today_output: { task: 'welding', count: 38 },
                forecast: { at_tempo: '15:10', with_evening: '15:40', ratio_days: 10 },
                table: { label: 'Зварка 1_0', since: '2026-11-06T05:40:00Z' },
                mark: { at: '2026-11-06T05:52:00Z', self: true },
            },
        ],
    ]);

    it('says today\u2019s output and the forecast under the name, from the day', () => {
        renderTab({
            workers: [welder],
            attendance: { 8: markedRecord },
            dayByWorker: DAY,
        });

        const card = cardButtonOf('Бондаренко Ігор');
        expect(card).toHaveTextContent('Зварка 1_0 · самовідмітка 07:52');
        expect(card).toHaveTextContent('сьогодні зварено 38 шт');
        expect(card).toHaveTextContent('за темпом норма о 15:10 · з поправкою на вечір ≈ 15:40');
    });

    it('draws no output line for somebody with nothing scanned', () => {
        renderTab({ workers: [worker], dayByWorker: new Map() });

        expect(cardButtonOf('Іван Коментований')).not.toHaveTextContent(/сьогодні/);
        expect(cardButtonOf('Іван Коментований')).not.toHaveTextContent(/за темпом/);
    });

    it('heads each run of one post once, with how many it holds', () => {
        renderTab({ workers: [welder, worker], rosterInTab: 2 });

        expect(screen.getByText('Зварник · 1')).toBeInTheDocument();
        expect(screen.getByText('Паяльщик · 1')).toBeInTheDocument();
    });

    it('sums the day above the list', () => {
        renderTab({ workers: [welder, worker], attendance: { 8: markedRecord }, rosterInTab: 2 });

        expect(screen.getByText('1 з 2')).toBeInTheDocument();
        expect(screen.getByText(/відмічені · 1 без відмітки · 0 відсутні/)).toBeInTheDocument();
        expect(screen.getByText(/· посада → прізвище/)).toBeInTheDocument();
        expect(screen.queryByText(/Показано/)).not.toBeInTheDocument();
    });

    it('counts each trade on its chip and narrows the list to it', () => {
        renderTab({ workers: [welder, worker], rosterInTab: 2 });

        const row = screen.getByRole('group', { name: 'Фільтр' });
        // The count is drawn, and left out of the name as on every chip here.
        const all = within(row).getByRole('button', { name: 'Усі' });
        expect(all).toHaveAttribute('aria-pressed', 'true');
        expect(all).toHaveTextContent('Усі2');
        const welding = within(row).getByRole('button', { name: 'Зварка' });
        expect(welding).toHaveTextContent('Зварка1');
        expect(within(row).getByRole('button', { name: 'Пайка' })).toHaveTextContent('Пайка1');
        // No assembler on this roster, so no «Збірка» chip to tap into nothing.
        expect(within(row).queryByRole('button', { name: /^Збірка/ })).not.toBeInTheDocument();

        fireEvent.click(welding);

        expect(welding).toHaveAttribute('aria-pressed', 'true');
        expect(screen.getByText('Бондаренко Ігор')).toBeInTheDocument();
        expect(screen.queryByText('Іван Коментований')).not.toBeInTheDocument();
        expect(screen.getByText(/Показано 1 з 2 · лише зварка/)).toBeInTheDocument();
    });

    it('draws the minutes as a second box, with no arrow', () => {
        renderTab({ workers: [welder], attendance: { 8: markedRecord }, rosterInTab: 1 });

        const minutes = screen.getByLabelText('Хвилин: Бондаренко Ігор');
        expect(minutes.tagName).toBe('SELECT');
        expect(minutes.parentElement?.textContent).not.toContain('▾');
    });

    it('draws no checkbox where the screen cannot write several at once', () => {
        renderTab({ workers: [worker] });

        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    });

    it('applies one state to everybody ticked and lets them go once it is done', async () => {
        const user = userEvent.setup();
        const applyToMany = vi.fn().mockResolvedValue({ refused: null });
        renderTab({ workers: [welder, worker], rosterInTab: 2, applyToMany });

        await user.click(screen.getByRole('checkbox', { name: 'Вибрати: Бондаренко Ігор' }));
        await user.click(screen.getByRole('checkbox', { name: 'Вибрати: Іван Коментований' }));
        const bar = screen.getByRole('region', { name: 'Вибрані люди' });
        expect(bar).toHaveTextContent('2 вибрано · ще не збережено');
        // On `body`, out of the tab's transformed box: a `fixed` bar inside it
        // was pinned to the foot of the whole list.
        expect(bar.parentElement).toBe(document.body);
        await user.click(within(bar).getByRole('button', { name: 'Змінити явку 2 людей' }));

        const popup = screen.getByRole('dialog', { name: 'Явка для 2 людей' });
        expect(popup).toHaveTextContent('Явку, яку закріпило керівництво, це не змінить.');
        await user.click(within(popup).getByRole('radio', { name: 'Лікарняний' }));
        // Hours are asked only for «Присутні».
        expect(within(popup).queryByLabelText('Годин кожному')).not.toBeInTheDocument();
        await user.click(within(popup).getByRole('button', { name: 'Застосувати до 2 людей' }));

        expect(applyToMany).toHaveBeenCalledWith([8, 5], { kind: 'absent', reason: 'sick' });
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(screen.queryByRole('region', { name: 'Вибрані люди' })).not.toBeInTheDocument();
    });

    it('sends the hours with «Присутні»', async () => {
        const user = userEvent.setup();
        const applyToMany = vi.fn().mockResolvedValue({ refused: null });
        renderTab({ workers: [worker], applyToMany });

        await user.click(screen.getByRole('checkbox', { name: 'Вибрати: Іван Коментований' }));
        await user.click(screen.getByRole('button', { name: 'Змінити явку 1 людини' }));
        const popup = screen.getByRole('dialog', { name: 'Явка для 1 людини' });
        await user.clear(within(popup).getByLabelText('Годин кожному'));
        await user.type(within(popup).getByLabelText('Годин кожному'), '8');
        await user.selectOptions(within(popup).getByLabelText('Хвилин кожному'), '30');
        await user.click(within(popup).getByRole('button', { name: 'Застосувати до 1 людини' }));

        expect(applyToMany).toHaveBeenCalledWith([5], { kind: 'present', hours: 8, minutes: 30 });
    });

    it('says a refusal in the popup and keeps it open (invariant 29)', async () => {
        const user = userEvent.setup();
        const applyToMany = vi
            .fn()
            .mockResolvedValue({ refused: 'Зміну вже здано - спершу відкличте звіт' });
        renderTab({ workers: [worker], applyToMany });

        await user.click(screen.getByRole('checkbox', { name: 'Вибрати: Іван Коментований' }));
        await user.click(screen.getByRole('button', { name: 'Змінити явку 1 людини' }));
        const popup = screen.getByRole('dialog', { name: 'Явка для 1 людини' });
        await user.click(within(popup).getByRole('button', { name: 'Застосувати до 1 людини' }));

        expect(await within(popup).findByRole('alert')).toHaveTextContent(
            'Зміну вже здано - спершу відкличте звіт',
        );
        expect(screen.getByRole('dialog', { name: 'Явка для 1 людини' })).toBeInTheDocument();
    });
});
