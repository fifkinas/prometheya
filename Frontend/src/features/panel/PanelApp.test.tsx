import { lazy, type ReactNode } from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import PanelApp from './PanelApp';
import { ControlPanelRedirect } from './PanelRedirects';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';
import { useOpenTrialCount } from '@/features/control-panel/useOpenTrialCount';
import { useUnreadRequestCount } from '@/features/control-panel/useUnreadRequestCount';
import { useChanges, useMarkChangesSeen } from '@/features/control-panel/changes/useChanges';
import type { ChangeEntry, ChangesList } from '@/api/changes.api';

vi.mock('@/features/auth/hooks/useManagementSession', () => ({
    useManagementSession: vi.fn(),
}));
vi.mock('@/features/control-panel/sections/useDirectorData', () => ({
    useDirectorData: vi.fn(),
}));
vi.mock('@/features/auth/hooks/useLogout', () => ({ useLogout: () => vi.fn() }));
// The count itself is the hook's own test; here it is only a number to draw.
vi.mock('@/features/control-panel/useOpenTrialCount', () => ({
    useOpenTrialCount: vi.fn(() => 0),
}));
// «ЗК-4»: the unread count is its hook's own test; here it is a number, and
// the office card only says where it was mounted.
vi.mock('@/features/control-panel/useUnreadRequestCount', () => ({
    useUnreadRequestCount: vi.fn(() => 0),
}));
vi.mock('@/features/control-panel/sections/widgets/WorkerRequestsPanel', () => ({
    default: () => <div>requests-card</div>,
}));
vi.mock('@/features/control-panel/GlobalSearch', () => ({ default: () => null }));
// «Нововведення» («Ю»): the read is a plain value here; the strip and the
// marks are drawn from it for real.
vi.mock('@/features/control-panel/changes/useChanges', () => ({
    useChanges: vi.fn(() => ({ data: undefined })),
    useMarkChangesSeen: vi.fn(),
}));
vi.mock('@/features/profile/MyProfileModal', () => ({ default: () => null }));

// Every item is its own test file. What this file is about is what the shell
// decides: which sections it draws, which item an address lands on, and what
// it hands the item.
vi.mock('@/features/control-panel/sections/ChangesTab', () => ({
    default: () => <div>changes-tab-stub</div>,
}));
// «Схема залу» lives inside «Огляд»; the stub only says whether the panel
// handed the tab the way to it.
vi.mock('@/features/control-panel/sections/widgets/MainTab.tsx', () => ({
    default: ({ openScheme, view }: { openScheme?: () => void; view?: string }) => (
        <>
            <div>main-tab-stub</div>
            <div>main-view:{view ?? 'own'}</div>
            {openScheme && (
                <button type="button" onClick={openScheme}>
                    open-scheme
                </button>
            )}
        </>
    ),
}));
vi.mock('@/features/control-panel/sections/WarehouseTab', () => ({
    default: () => <div>warehouse-tab-stub</div>,
}));
vi.mock('@/features/control-panel/sections/BatteriesTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/QualityTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/PrintersTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/AudioTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/people/PeopleTab', () => ({
    default: () => <p>people-trainees</p>,
}));
// «Люди › Список» (3d-1): the one list says whom the panel asked it to open.
vi.mock('@/features/control-panel/sections/people/PeopleRoster', () => ({
    default: ({
        focusWorkerId,
        showTodo,
        canSeeIncomplete,
    }: {
        focusWorkerId: number | null;
        showTodo: boolean;
        canSeeIncomplete: boolean;
    }) => (
        <>
            <p>people-tab:{String(focusWorkerId)}</p>
            <p>people-todo:{String(showTodo)}</p>
            <p>people-incomplete:{String(canSeeIncomplete)}</p>
        </>
    ),
}));
// «Оплати» and «Посади» print the props the panel hands them: HR reaches both
// with the rights read off her session, never off her role (3d-1, from the HR
// page's own tests).
vi.mock('@/features/control-panel/sections/PaymentsTab', () => ({
    default: ({ canPay, canOverride }: { canPay?: boolean; canOverride?: boolean }) => (
        <div>
            Таблиця оплат: {String(canPay)}/{String(canOverride)}
        </div>
    ),
}));
vi.mock('@/features/control-panel/sections/widgets/SpecializationsPanel', () => ({
    default: ({ canEditBundles }: { canEditBundles?: boolean }) => (
        <div>Довідник посад: {String(canEditBundles)}</div>
    ),
}));
// Not a stub: what «Друк» shows depends on the one prop the panel once left
// out, so the mock prints it («Р-1»).
vi.mock('@/features/staff/PrintPanel', () => ({
    default: ({ printFor }: { printFor?: string }) => <div>printFor:{printFor ?? 'undefined'}</div>,
}));
vi.mock('@/features/control-panel/sections/widgets/AuditTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/InstructionsTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/SystemTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/SecurityTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/DevicesTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/door/DoorTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/OrdersTab', () => ({
    default: () => <div>orders-tab-stub</div>,
}));
vi.mock('@/features/control-panel/sections/production/ProductionSection', () => ({
    default: () => null,
}));
// «Зміна» and the HR page: the two pages brought in, each says how it was mounted.
vi.mock('@/TabletApp/components/ForemanDashboard', () => ({
    default: ({ embedded, tab }: { embedded?: boolean; tab?: string }) => (
        <>
            <p>foreman-dashboard:{embedded ? 'embedded' : 'page'}</p>
            <p>shift-tab:{tab ?? 'none'}</p>
        </>
    ),
}));
vi.mock('@/TabletApp/components/HRDashboardDirect', () => ({
    default: ({ only }: { only?: readonly string[] }) => (
        <p>hr-body:{only ? only.join('+') : 'every-tab'}</p>
    ),
}));
// «Розподіл» («И-6e»): the board says how it was mounted and hands back the
// one call the panel gives it.
vi.mock('@/features/personnel/PersonnelBoard', () => ({
    default: ({
        embedded,
        onOpenCard,
        initialMode,
    }: {
        embedded?: boolean;
        onOpenCard?: (workerId: number) => void;
        initialMode?: string;
    }) => (
        <div>
            <p>personnel-board:{embedded ? 'embedded' : 'page'}</p>
            <p>board-mode:{initialMode ?? 'remembered'}</p>
            <button type="button" onClick={() => onOpenCard?.(31)}>
                open-card-31
            </button>
        </div>
    ),
}));

/** What check-session answers for whoever opened the panel. */
function withSession(
    permissions: string[],
    {
        printFor = 'nobody',
        sections = null,
        askedAboutTrials = false,
        isExternal = false,
        rank = 4,
    }: {
        printFor?: 'plant' | 'trade' | 'nobody';
        sections?: string[] | null;
        askedAboutTrials?: boolean;
        isExternal?: boolean;
        rank?: number;
    } = {},
) {
    vi.mocked(useManagementSession).mockReturnValue({
        isLoading: false,
        isReady: true,
        workerId: '028',
        fullName: isExternal ? 'Партнер Із Дніпра' : 'Груп Лідер',
        isExternal,
        role: 'post_12',
        rank,
        roleLabel: 'Груп лідер',
        permissions,
        printFor,
        printRole: null,
        guards: null,
        sections,
        mayEndTrial: askedAboutTrials,
        askedAboutTrials,
    } as unknown as ReturnType<typeof useManagementSession>);
}

const markSeen = vi.fn();

/** What GET /changes answers: these entries (newest first), read up to `seenAt`. */
function withChanges(entries: ChangeEntry[], seenAt: string | null = null, version = '1.02.03') {
    vi.mocked(useChanges).mockReturnValue({
        data: {
            version,
            built_at: null,
            seen_at: seenAt,
            kinds: [],
            sections: [],
            entries,
        } satisfies ChangesList,
    } as unknown as ReturnType<typeof useChanges>);
}

const entry = (at: string, section: string, text: string): ChangeEntry => ({
    at,
    kind: 'new',
    section,
    text,
    by: 'Стас, програміст',
});

/** The panel's routes as App.tsx mounts them, opened at `path`. */
function renderAt(path: string, renderPerson?: (workerId: number) => ReactNode) {
    window.history.replaceState(null, '', path);
    // A client of its own per test: the panel prefetches as a tab is
    // approached («Р-27i»), and nothing here may share a cache.
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <BrowserRouter>
                <Routes>
                    <Route
                        path="/panel/*"
                        element={<PanelApp {...(renderPerson && { renderPerson })} />}
                    />
                    <Route path="/control-panel/*" element={<ControlPanelRedirect />} />
                    <Route path="/cabinet" element={<p>cabinet-page</p>} />
                </Routes>
            </BrowserRouter>
        </QueryClientProvider>,
    );
}

/** The sidebar's section names, in order, with their badge or «нове» mark. */
const sidebar = () =>
    within(screen.getByRole('navigation', { name: 'Розділи панелі' }))
        .getAllByRole('link')
        .map((link) => link.textContent);

/** The section's own row of tabs. */
const itemTabs = () =>
    screen
        .queryAllByRole('tab')
        .filter((tab) => !tab.id.startsWith('tab-sec-'))
        .map((tab) => tab.textContent);

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(useChanges).mockReturnValue({ data: undefined } as unknown as ReturnType<
        typeof useChanges
    >);
    vi.mocked(useMarkChangesSeen).mockReturnValue({
        mutate: markSeen,
        isPending: false,
    } as unknown as ReturnType<typeof useMarkChangesSeen>);
    // clearAllMocks keeps a return value set by an earlier test.
    vi.mocked(useOpenTrialCount).mockReturnValue(0);
    vi.mocked(useUnreadRequestCount).mockReturnValue(0);
    window.localStorage.clear();
    vi.mocked(useDirectorData).mockReturnValue({
        data: { workers: [], materials: [] },
        isLoading: false,
        isError: false,
        isLive: true,
        dataUpdatedAt: 0,
        refetch: vi.fn(),
    } as unknown as ReturnType<typeof useDirectorData>);
});

afterEach(() => {
    window.history.replaceState(null, '', '/');
});

/**
 * The door: when no section opens, the panel says so in words and offers the
 * way to the cabinet («Л-2d», fix 5 — a blank screen read as a broken build).
 */
describe('The panel with nothing open', () => {
    it('says the panel opened and that each section needs its own right', () => {
        withSession(['access_control_panel']);
        renderAt('/panel');

        expect(
            screen.getByText('Панель відкрито, але жоден розділ вам не доступний'),
        ).toBeInTheDocument();
        expect(screen.getByText(/Огляд, Виробництво, Якість, Склад/)).toBeInTheDocument();
        expect(screen.getByText(/Попросіть директора/)).toBeInTheDocument();
        expect(screen.queryByText('main-tab-stub')).not.toBeInTheDocument();
    });

    it('offers «До кабінету», which leads there', async () => {
        const user = userEvent.setup();
        withSession(['access_control_panel']);
        renderAt('/panel');

        await user.click(screen.getByRole('button', { name: 'До кабінету' }));
        expect(screen.getByText('cabinet-page')).toBeInTheDocument();
    });

    it('opens on the first section this person actually holds', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        renderAt('/panel');

        expect(screen.getByText('main-tab-stub')).toBeInTheDocument();
        expect(window.location.pathname).toBe('/panel/overview/today');
    });
});

describe('The panel and the address', () => {
    it('lands a desktop on «Огляд» and draws the section’s tabs as one row', () => {
        withSession(['access_control_panel', 'view_all_logs', 'view_action_logs']);
        renderAt('/panel');

        // The section's heading; the phone strip's title says the same below 768.
        expect(screen.getAllByRole('heading', { level: 1, name: 'Огляд' })).toHaveLength(2);
        expect(itemTabs()).toEqual(['Сьогодні', 'Зал']);
        // R3: «Журнал» left «Огляд» for «Безпека».
        expect(sidebar()).toContain('Безпека');
    });

    it('opens the tab the address names, and switches tab by address', async () => {
        const user = userEvent.setup();
        withSession(['access_control_panel', 'view_all_logs', 'register_workers']);
        renderAt('/panel/people/list');

        expect(screen.getByText('people-tab:null')).toBeInTheDocument();
        // «До заповнення» is the one list's filter chip since 3d-1, not a
        // block of the HR body under it.
        expect(screen.queryByText('hr-body:hr-todo')).not.toBeInTheDocument();
        expect(itemTabs()).toEqual(['Список', 'Явка', 'Стажування']);
        await user.click(screen.getByRole('tab', { name: 'Явка' }));
        expect(window.location.pathname).toBe('/panel/people/attendance');
        expect(screen.getByText('hr-body:hr-calendar')).toBeInTheDocument();
    });

    it('sends a tab this session does not open to the landing', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        renderAt('/panel/system/devices');

        expect(window.location.pathname).toBe('/panel/overview/today');
    });

    // One release of redirects, then row «Р-27c» deletes them.
    it('takes an address of the eight-section panel to where the item lives now', () => {
        withSession(['access_control_panel', 'view_all_logs', 'register_workers']);
        renderAt('/panel/people/staff');

        expect(window.location.pathname).toBe('/panel/people/list');
        expect(screen.getByText('people-tab:null')).toBeInTheDocument();
    });

    it('carries the query along a redirect: the Telegram link to a model', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        renderAt('/panel/production/batteries?model=12');

        expect(window.location.pathname).toBe('/panel/catalog/batteries');
        expect(window.location.search).toBe('?model=12');
    });

    it('sends an old address whose new place is shut to the landing', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        renderAt('/panel/overview/audit');

        expect(window.location.pathname).toBe('/panel/overview/today');
    });

    it('forgets the control panel’s remembered section and never reads it', () => {
        window.localStorage.setItem('director_active_tab', JSON.stringify('people'));
        withSession(['access_control_panel', 'view_all_logs']);
        renderAt('/panel');

        expect(screen.getByText('main-tab-stub')).toBeInTheDocument();
        expect(window.localStorage.getItem('director_active_tab')).toBeNull();
    });

    // «Р-27e»: the bare `/panel/<section>` is only ever redirected, and the
    // redirect once tore the shell down — so no sidebar link names it.
    it('links every section by its first tab’s whole address', () => {
        withSession(['access_control_panel', 'view_all_logs', 'register_workers']);
        renderAt('/panel');

        const links = within(screen.getByRole('navigation', { name: 'Розділи панелі' }))
            .getAllByRole('link')
            .map((link) => link.getAttribute('href'));
        expect(links).toContain('/panel/overview/today');
        expect(links).toContain('/panel/people/list');
        expect(links.every((href) => /^\/panel\/[^/]+\/[^/]+$/.test(href ?? ''))).toBe(true);
    });

    it('does nothing on a click at the section or the tab already open', async () => {
        const user = userEvent.setup();
        withSession(['access_control_panel', 'view_all_logs', 'register_workers']);
        renderAt('/panel/people/list');
        const before = window.history.length;
        const drawn = screen.getByText('people-tab:null');

        const nav = screen.getByRole('navigation', { name: 'Розділи панелі' });
        await user.click(within(nav).getByRole('link', { name: /^Люди/ }));
        // The section's own tab, not the phone strip's section tab.
        const itemTab = screen
            .getAllByRole('tab', { name: 'Список' })
            .find((tab) => !tab.id.startsWith('tab-sec-'));
        expect(itemTab).toBeDefined();
        if (itemTab) await user.click(itemTab);

        expect(window.history.length).toBe(before);
        expect(window.location.pathname).toBe('/panel/people/list');
        // The same node: nothing was drawn anew.
        expect(screen.getByText('people-tab:null')).toBe(drawn);
    });

    it('keeps the sidebar while the content area waits for a lazy screen', async () => {
        withSession(['access_control_panel', 'view_all_logs', 'register_workers']);
        // A screen whose chunk never arrives.
        const Never = lazy(() => new Promise<{ default: () => null }>(() => undefined));
        renderAt('/panel/people/31', () => <Never />);

        expect(await screen.findByTestId('panel-content-loading')).toBeInTheDocument();
        expect(screen.getByTestId('panel-nav')).toBeInTheDocument();
        expect(screen.getByRole('navigation', { name: 'Розділи панелі' })).toBeInTheDocument();
    });

    it('takes an old `/control-panel/<item>` address to the same item', () => {
        withSession(['access_control_panel', 'manage_orders'], { sections: ['orders'] });
        renderAt('/control-panel/orders');

        expect(window.location.pathname).toBe('/panel/production/orders');
        expect(screen.getByText('orders-tab-stub')).toBeInTheDocument();
    });
});

/**
 * A foreman without the panel right: what his page carried, under the ten
 * sections — «Зміна», the people list, «Друк» and his own «Рухи».
 */
describe('The panel for a foreman', () => {
    const FOREMAN = ['submit_reports', 'print_labels', 'register_workers', 'view_all_logs'];

    it('draws his four sections, and the foreman’s panel inside «Зміна», embedded', () => {
        withSession(FOREMAN, { rank: 3 });
        renderAt('/panel');

        expect(sidebar()).toEqual(['Зміна', 'Люди', 'Друк', 'Склад']);
        expect(window.location.pathname).toBe('/panel/shift/hours');
        expect(itemTabs()).toEqual(['Люди і години', 'Виробіток', 'Брак']);
        expect(screen.getByText('foreman-dashboard:embedded')).toBeInTheDocument();
        expect(screen.getByText('shift-tab:ATTENDANCE')).toBeInTheDocument();
        // Not behind the door: the director's dashboard is not read for him.
        expect(useDirectorData).toHaveBeenCalledWith(null, expect.any(String), FOREMAN, false);
    });

    it('draws «Брак» as the foreman’s book on its own tab (3d-2)', () => {
        withSession(FOREMAN, { rank: 3 });
        renderAt('/panel/shift/defects');

        expect(window.location.pathname).toBe('/panel/shift/defects');
        expect(screen.getByText('shift-tab:DEFECTS')).toBeInTheDocument();
    });

    it('sends him from «День», which is not his, to his shift', () => {
        withSession(FOREMAN, { rank: 3 });
        renderAt('/panel/shift/day');

        expect(window.location.pathname).toBe('/panel/shift/hours');
        expect(screen.queryByText(/main-view:/)).not.toBeInTheDocument();
    });

    it('takes the old foreman address of the eight-section panel to «Люди і години»', () => {
        withSession(FOREMAN, { rank: 3 });
        renderAt('/panel/shift/shift');

        expect(window.location.pathname).toBe('/panel/shift/hours');
        expect(screen.getByText('shift-tab:ATTENDANCE')).toBeInTheDocument();
    });
});

/** «Зміна › День» (3d-2): the shift's life for whoever closes the day. */
describe('The panel’s «День»', () => {
    it('gives the director four tabs in «Зміна» and draws «День» from the day’s blocks', () => {
        withSession(['access_control_panel', 'view_all_logs', 'submit_reports', 'manage_system'], {
            rank: 6,
        });
        renderAt('/panel/shift/day');

        expect(window.location.pathname).toBe('/panel/shift/day');
        expect(itemTabs()).toEqual(['Люди і години', 'Виробіток', 'Брак', 'День']);
        expect(screen.getByText('main-view:export')).toBeInTheDocument();
        // The counters and the roster left «День» for «Люди › Явка».
        expect(screen.queryByText('main-view:roster')).not.toBeInTheDocument();
    });
});

/** «Люди › Явка» (P-105b, row «Люди», 13.11.2026): the day's roster, then the calendar and the door. */
describe('The panel’s «Явка»', () => {
    it('draws the day’s roster first for a director, then the HR calendar', () => {
        withSession(['access_control_panel', 'view_all_logs', 'submit_reports', 'manage_system'], {
            rank: 6,
        });
        renderAt('/panel/people/attendance');

        expect(window.location.pathname).toBe('/panel/people/attendance');
        const roster = screen.getByText('main-view:roster');
        const calendar = screen.getByText('hr-body:hr-calendar');
        expect(
            roster.compareDocumentPosition(calendar) & Node.DOCUMENT_POSITION_FOLLOWING,
        ).toBeTruthy();
    });

    it('draws HR her «Явка» as before, without the roster', () => {
        withSession([
            'view_own_logs',
            'view_all_logs',
            'override_attendance',
            'download_excel',
            'export_salary',
            'register_workers',
            'archive_workers',
            'manage_posts',
            'assign_roles',
            'lead_everyone',
        ]);
        renderAt('/panel/people/attendance');

        expect(window.location.pathname).toBe('/panel/people/attendance');
        expect(screen.getByText('hr-body:hr-calendar')).toBeInTheDocument();
        expect(screen.queryByText(/main-view:/)).not.toBeInTheDocument();
    });
});

/**
 * The order partner from Dnipro («У-1»): the panel hands its reads his rights,
 * names him from the session, and offers him no worker's cabinet.
 */
describe('The panel for an outside partner', () => {
    const rights = ['access_control_panel', 'manage_orders'];

    it("hands the panel's reads the session's own rights", () => {
        withSession(rights, { sections: ['orders'], isExternal: true });
        renderAt('/panel');

        expect(useDirectorData).toHaveBeenCalledWith('028', expect.any(String), rights, false);
        expect(sidebar()).toEqual(['Виробництво']);
        // R6: one tab, so no row, and the title is the tab's name.
        expect(itemTabs()).toEqual([]);
        expect(screen.getAllByRole('heading', { level: 1, name: 'Замовлення' })).toHaveLength(2);
    });

    it('names him from the session', () => {
        withSession(rights, { sections: ['orders'], isExternal: true });
        renderAt('/panel');

        expect(screen.getAllByText('Партнер Із Дніпра').length).toBeGreaterThan(0);
    });
});

/** «Р-1»: the print tab gets the server's own reach. */
describe('The panel and the print tab', () => {
    it("hands the print tab the server's own reach", () => {
        withSession(['access_control_panel', 'print_labels', 'print_for_others'], {
            printFor: 'plant',
        });
        renderAt('/panel/production/print');

        expect(window.location.pathname).toBe('/panel/print/workers');
        expect(screen.getByText('printFor:plant')).toBeInTheDocument();
    });

    it('passes «nobody» through unchanged for a post with no trade', () => {
        withSession(['access_control_panel', 'print_labels']);
        renderAt('/panel/print/batteries');

        expect(screen.getByText('printFor:nobody')).toBeInTheDocument();
    });
});

/** «Р-16»: a bundle narrowed to a list of sections. */
describe('The panel narrowed to a list of sections', () => {
    const LEADER = [
        'access_control_panel',
        'view_all_logs',
        'manage_printers',
        'view_action_logs',
        'print_labels',
    ];

    it('draws only the items on the list, wherever they live now', () => {
        withSession(LEADER, { sections: ['main', 'printers', 'audit'] });
        renderAt('/panel');

        // «Люди» by its «Явка» alone: the day's roster opens by `main` (13.11.2026).
        expect(sidebar()).toEqual(['Огляд', 'Зміна', 'Люди', 'Виробництво', 'Система', 'Безпека']);
        expect(itemTabs()).toEqual(['Сьогодні', 'Зал']);
    });

    it('falls back to every item the rights allow when the list is absent', () => {
        withSession(LEADER);
        renderAt('/panel');

        expect(sidebar()).toEqual([
            'Огляд',
            'Зміна',
            'Люди',
            'Виробництво',
            'Друк',
            'Каталог',
            'Якість',
            'Система',
            'Безпека',
        ]);
    });
});

/** «Р-17»: the open trial questions as a count on «Люди». */
describe('The panel and the open trial questions', () => {
    const LEAD = ['access_control_panel', 'view_all_logs', 'register_workers'];

    it('counts the open questions on «Люди» for the ranks they are put to', () => {
        vi.mocked(useOpenTrialCount).mockReturnValue(2);
        withSession(LEAD, { askedAboutTrials: true });
        renderAt('/panel');

        expect(sidebar()).toContain('Люди2');
        expect(useOpenTrialCount).toHaveBeenLastCalledWith(true);
    });

    it('asks nothing for somebody the question is not put to', () => {
        withSession(LEAD);
        renderAt('/panel');

        expect(useOpenTrialCount).toHaveBeenLastCalledWith(false);
    });

    it('asks nothing without the right that opens the list in «Люди»', () => {
        withSession(['access_control_panel', 'view_all_logs'], { askedAboutTrials: true });
        renderAt('/panel');

        expect(useOpenTrialCount).toHaveBeenLastCalledWith(false);
    });
});

/**
 * «ЗК-4»: an unread «Звернення» marks the section and the tab that hold the
 * office card for this reader, and a reader no mount reaches finds the card
 * on his first tab.
 */
describe('The panel and the unread «Звернення»', () => {
    const DOOR = 'access_control_panel';
    const nav = () => screen.getByRole('navigation', { name: 'Розділи панелі' });

    it('marks the home section while a request waits unread', () => {
        vi.mocked(useUnreadRequestCount).mockReturnValue(2);
        withSession([DOOR, 'view_all_logs', 'export_salary']);
        renderAt('/panel');

        expect(within(nav()).getByRole('link', { name: /Люди/ })).toHaveTextContent('нове');
        expect(within(nav()).getByRole('link', { name: /Огляд/ })).not.toHaveTextContent('нове');
        expect(useUnreadRequestCount).toHaveBeenLastCalledWith(true);
    });

    it('marks nothing when nothing waits unread', () => {
        withSession([DOOR, 'view_all_logs', 'export_salary']);
        renderAt('/panel');

        expect(sidebar().some((label) => label?.includes('нове'))).toBe(false);
    });

    it('keeps the mark of a fresh change when nothing waits unread', () => {
        withSession([DOOR, 'view_all_logs', 'export_salary']);
        withChanges([entry(new Date().toISOString(), 'people', 'Люди: нова кнопка.')]);
        renderAt('/panel');

        expect(within(nav()).getByRole('link', { name: /Люди/ })).toHaveTextContent('нове');
    });

    it('lets a count on the same section win over the mark', () => {
        vi.mocked(useOpenTrialCount).mockReturnValue(2);
        vi.mocked(useUnreadRequestCount).mockReturnValue(1);
        withSession([DOOR, 'view_all_logs', 'register_workers', 'export_salary'], {
            askedAboutTrials: true,
        });
        renderAt('/panel');

        expect(sidebar()).toContain('Люди2');
    });

    it('marks the tab that holds the card, by the same «нове» as a change', () => {
        vi.mocked(useUnreadRequestCount).mockReturnValue(1);
        withSession([DOOR, 'view_all_logs', 'answer_staff_requests']);
        renderAt('/panel/people/attendance');

        expect(screen.getByRole('tab', { name: /Список/ })).toHaveTextContent('нове');
        expect(screen.getByRole('tab', { name: /Явка/ })).not.toHaveTextContent('нове');
    });

    it('asks nothing for a viewer without any of the three rights', () => {
        withSession([DOOR, 'view_all_logs', 'manage_system']);
        renderAt('/panel');

        expect(useUnreadRequestCount).toHaveBeenLastCalledWith(false);
    });

    it('draws the card exactly once on the fallback tab of a bug reader without «Стан»', () => {
        withSession([DOOR, 'view_all_logs', 'answer_bug_reports']);
        renderAt('/panel/overview/today');

        expect(screen.getAllByText('requests-card')).toHaveLength(1);
        expect(screen.getByText('main-tab-stub')).toBeInTheDocument();
        expect(useUnreadRequestCount).toHaveBeenLastCalledWith(true);
    });

    it('never adds the fallback for a viewer whose card has a home', () => {
        withSession([DOOR, 'view_all_logs', 'answer_staff_requests']);
        const { unmount } = renderAt('/panel/overview/today');
        expect(screen.queryByText('requests-card')).not.toBeInTheDocument();
        unmount();

        renderAt('/panel/people/list');
        expect(screen.getAllByText('requests-card')).toHaveLength(1);
    });
});

/** «Відкрити картку» on the board («И-6») lands as `?worker=<id>`. */
describe('The panel opened for one person', () => {
    it('opens «Люди» on the person named in the address, once', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        renderAt('/control-panel?worker=57');

        expect(screen.getByText('people-tab:57')).toBeInTheDocument();
        expect(window.location.pathname).toBe('/panel/people/list');
        expect(window.location.search).toBe('');
    });

    it('goes to «Люди» from the bare panel address too', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        renderAt('/panel?worker=57');

        expect(screen.getByText('people-tab:57')).toBeInTheDocument();
    });

    it('ignores a parameter that is not a worker id', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        renderAt('/panel?worker=abc');

        expect(screen.queryByText(/people-tab:/)).not.toBeInTheDocument();
        expect(screen.getByText('main-tab-stub')).toBeInTheDocument();
    });
});

/** «Розподіл» («И-6e»): by rank, rank 5 and up. */
describe('The panel and «Розподіл»', () => {
    const rights = ['access_control_panel', 'view_all_logs'];

    it('offers the tab in «Люди» from rank 5 and draws the board inside', async () => {
        withSession(rights, { rank: 5 });
        renderAt('/panel/people/board');

        expect(itemTabs()).toEqual(['Список', 'Явка', 'Розподіл']);
        expect(await screen.findByText('personnel-board:embedded')).toBeInTheDocument();
    });

    it('opens the one card over the board when the board asks for it (R4)', async () => {
        const user = userEvent.setup();
        withSession([...rights, 'submit_reports'], { rank: 5 });
        renderAt('/panel/people/board');

        await user.click(await screen.findByRole('button', { name: 'open-card-31' }));

        // The drawer's address; the hall stays where it was under it.
        expect(new URLSearchParams(window.location.search).get('person')).toBe('31');
        expect(window.location.pathname).toBe('/panel/people/board');
        expect(screen.getByText('personnel-board:embedded')).toBeInTheDocument();
    });

    it('opens the person page from the board for a viewer the server reads no cards for', async () => {
        const user = userEvent.setup();
        withSession(rights, { rank: 5 });
        renderAt('/panel/people/board', (workerId) => <p>person-page:{workerId}</p>);

        await user.click(await screen.findByRole('button', { name: 'open-card-31' }));

        expect(window.location.pathname).toBe('/panel/people/31');
        expect(await screen.findByText('person-page:31')).toBeInTheDocument();
    });

    it('is absent at rank 4, and its address falls back to the landing', () => {
        withSession(rights, { rank: 4 });
        renderAt('/panel/people/board');

        expect(screen.queryByText(/personnel-board/)).not.toBeInTheDocument();
        expect(screen.getByText('main-tab-stub')).toBeInTheDocument();
    });

    it('is reached by its old address at rank 5', async () => {
        withSession(rights, { rank: 5 });
        renderAt('/panel/people/personnel');

        expect(await screen.findByText('personnel-board:embedded')).toBeInTheDocument();
        expect(window.location.pathname).toBe('/panel/people/board');
    });
});

/** «Схема залу» («Я-2») lands as `?mode=scheme`. */
describe('The panel opened for the hall scheme', () => {
    const rights = ['access_control_panel', 'view_all_logs'];

    it('opens «Розподіл» in «Схема» from the address, once', async () => {
        withSession(rights, { rank: 5 });
        renderAt('/control-panel?mode=scheme');

        expect(await screen.findByText('personnel-board:embedded')).toBeInTheDocument();
        expect(screen.getByText('board-mode:scheme')).toBeInTheDocument();
        expect(window.location.search).toBe('');
    });

    it('opens no board from `?mode=scheme` below rank 5', async () => {
        withSession(rights, { rank: 4 });
        renderAt('/panel?mode=scheme');

        await waitFor(() => expect(screen.queryByText(/Завантажуємо панель/)).toBeNull());
        expect(screen.queryByText('personnel-board:embedded')).not.toBeInTheDocument();
    });

    it('switches to «Розподіл» in «Схема» from «Схема залу», without a page load', async () => {
        withSession(rights, { rank: 5 });
        renderAt('/panel');

        fireEvent.click(await screen.findByRole('button', { name: 'open-scheme' }));

        expect(await screen.findByText('personnel-board:embedded')).toBeInTheDocument();
        expect(screen.getByText('board-mode:scheme')).toBeInTheDocument();
    });

    it('hands «Огляд» no «Схема залу» below rank 5', () => {
        withSession(rights, { rank: 4 });
        renderAt('/panel');

        expect(screen.getByText('main-tab-stub')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'open-scheme' })).not.toBeInTheDocument();
    });

    it('leaves the board to its remembered mode without the parameter', async () => {
        withSession(rights, { rank: 5 });
        renderAt('/panel/people/board');

        expect(await screen.findByText('board-mode:remembered')).toBeInTheDocument();
    });
});

/** «Нововведення» («Ю»): «нове» on the section, one line inside the item. */
describe('The panel and «Нововведення»', () => {
    const recent = (hoursAgo: number) => new Date(Date.now() - hoursAgo * 3_600_000).toISOString();

    it('marks the section a recent change is about, and no other', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        withChanges([entry(recent(1), 'people', 'Люди: нова кнопка.')]);
        renderAt('/panel');

        const nav = screen.getByRole('navigation', { name: 'Розділи панелі' });
        expect(within(nav).getByRole('link', { name: /Люди/ })).toHaveTextContent('нове');
        expect(within(nav).getByRole('link', { name: /Огляд/ })).not.toHaveTextContent('нове');
    });

    it('marks nothing older than seven days, nor anything already read', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        withChanges(
            [
                entry(recent(2), 'main', 'Огляд: прочитане.'),
                entry(recent(8 * 24), 'people', 'Люди: давнє.'),
            ],
            recent(1.5),
        );
        renderAt('/panel');

        expect(sidebar().some((label) => label?.includes('нове'))).toBe(false);
        expect(screen.queryByText(/Нове у цьому розділі/)).not.toBeInTheDocument();
    });

    it('says the newest line inside the item and reads the whole list on «Прочитано»', () => {
        const newestOfAll = recent(0.5);
        withSession(['access_control_panel', 'view_all_logs']);
        withChanges([
            entry(newestOfAll, 'people', 'Люди: зовсім нове.'),
            entry(recent(1), 'main', 'Огляд: новий рядок.'),
            entry(recent(3), 'main', 'Огляд: старіший рядок.'),
        ]);
        renderAt('/panel');

        expect(screen.getByText('Огляд: новий рядок.')).toBeInTheDocument();
        expect(screen.queryByText('Огляд: старіший рядок.')).not.toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'ще 1' }));
        expect(screen.getByText('Огляд: старіший рядок.')).toBeInTheDocument();
        expect(screen.queryByText('Люди: зовсім нове.')).not.toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: 'Прочитано' }));
        expect(markSeen).toHaveBeenCalledWith(newestOfAll);
    });

    // «Р-27e»: the version lives in «Нововведення» («ChangesTab» tells it on
    // top), not at the bottom of every item.
    it('draws no version line at the bottom of an item', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        withChanges([], null, '1.02.07');
        renderAt('/panel');

        expect(screen.getByText('main-tab-stub')).toBeInTheDocument();
        expect(screen.queryByText(/Версія 1\.02\.07/)).not.toBeInTheDocument();
    });

    it('opens «Система › Нововведення» at rank 6 and not at rank 5', () => {
        withSession(['access_control_panel', 'view_all_logs'], { rank: 5 });
        const { unmount } = renderAt('/panel/system/changes');
        expect(screen.queryByText('changes-tab-stub')).not.toBeInTheDocument();
        expect(window.location.pathname).toBe('/panel/overview/today');
        unmount();

        withSession(['access_control_panel', 'view_all_logs'], { rank: 6 });
        renderAt('/panel/overview/changes');
        expect(window.location.pathname).toBe('/panel/system/changes');
        expect(screen.getByText('changes-tab-stub')).toBeInTheDocument();
    });
});

/**
 * HR's «Оплати» and «Посади» («Е9», 21.08.2026): one copy each since
 * «Р-27d» 3d-1, the tabs of «Люди» — the HR page drew its own until then.
 */
describe('The panel for the HR manager: «Оплати» and «Посади»', () => {
    const HR = ['view_all_logs', 'register_workers'];

    it('hands the posts dictionary over without the rights matrix', async () => {
        // The owner, 21.08.2026: «когда бригадир добавит специальность hr».
        // canEditBundles={false} is the whole difference from the director's
        // copy: which permissions a post grants stays a MANAGE_SYSTEM question.
        withSession([...HR, 'manage_posts']);
        renderAt('/panel/people/posts');

        expect(await screen.findByText('Довідник посад: false')).toBeInTheDocument();
    });

    it('has no «Посади» for somebody without manage_posts', () => {
        withSession(HR);
        renderAt('/panel/people/list');

        expect(itemTabs()).not.toContain('Посади');
    });

    it('gives «Оплати» to a holder of export_salary, override read on its own', async () => {
        // canOverride is override_attendance, a separate right: settling money
        // and correcting a day are not the same permission.
        withSession([...HR, 'export_salary']);
        const { unmount } = renderAt('/panel/people/payments');
        expect(await screen.findByText('Таблиця оплат: true/false')).toBeInTheDocument();
        unmount();

        withSession(['view_all_logs', 'export_salary', 'override_attendance']);
        renderAt('/panel/people/payments');
        expect(await screen.findByText('Таблиця оплат: true/true')).toBeInTheDocument();
    });

    it('draws one «Оплати», never a second copy inside another tab', async () => {
        withSession([...HR, 'export_salary']);
        renderAt('/panel/people/payments');

        expect(await screen.findAllByText(/Таблиця оплат/)).toHaveLength(1);
    });

    // The accountant (night smoke, FAIL 2): «До заповнення» holds two
    // worklists, the blank cards behind register_workers on the server and
    // the finished trials behind export_salary. She keeps the chip for the
    // trials and never sends the request she would be refused; a viewer with
    // neither right gets no chip.
    it('opens each «До заповнення» worklist on its own right', async () => {
        withSession(['access_control_panel', 'view_all_logs', 'export_salary']);
        const accountant = renderAt('/panel/people/list');
        expect(await screen.findByText('people-todo:true')).toBeInTheDocument();
        expect(screen.getByText('people-incomplete:false')).toBeInTheDocument();
        accountant.unmount();

        withSession(['access_control_panel', 'view_all_logs']);
        const reader = renderAt('/panel/people/list');
        expect(await screen.findByText('people-todo:false')).toBeInTheDocument();
        reader.unmount();

        withSession(HR);
        renderAt('/panel/people/list');
        expect(await screen.findByText('people-todo:true')).toBeInTheDocument();
        expect(screen.getByText('people-incomplete:true')).toBeInTheDocument();
    });

    it('has no «Оплати» without export_salary', () => {
        // «Люди» opens on view_all_logs, so a foreman can be standing in front
        // of it — and pay is not his to read.
        withSession(HR);
        renderAt('/panel/people/list');

        expect(itemTabs()).not.toContain('Оплати');
        expect(screen.queryByText(/Таблиця оплат/)).not.toBeInTheDocument();
    });
});

/** «Р-27d» 3d-5: the phone's dock and the tablet rail's connection line. */
describe('The panel on a phone and on a wall tablet', () => {
    const everything = [
        'access_control_panel',
        'view_all_logs',
        'view_production',
        'submit_reports',
        'print_labels',
        'register_workers',
        'manage_orders',
        'view_warehouse',
        'manage_system',
        'view_action_logs',
    ];

    it('draws the sections in the dock and no section strip at the top', () => {
        withSession(everything, { rank: 6 });
        renderAt('/panel/overview/today');

        const dock = screen.getByRole('navigation', { name: 'Розділи' });
        expect(
            within(dock)
                .getAllByRole('link')
                .map((link) => link.textContent),
        ).toEqual(['Огляд', 'Зміна', 'Люди', 'Виробництво']);
        expect(within(dock).getByRole('button', { name: 'Ще' })).toBeInTheDocument();
        // The old phone strip was a tablist named «Розділи» of `tab-sec-*` tabs.
        expect(screen.queryByRole('tablist', { name: 'Розділи' })).not.toBeInTheDocument();
        expect(screen.queryAllByRole('tab').filter((tab) => tab.id.startsWith('tab-sec-'))).toEqual(
            [],
        );
    });

    it('leaves the dock its height under the content below 768 px', () => {
        withSession(everything, { rank: 6 });
        renderAt('/panel/overview/today');

        const content = screen.getByText('main-tab-stub').closest('div.flex-1');
        expect(content?.className).toContain(
            'pb-[calc(var(--panel-dock-h)+env(safe-area-inset-bottom)+16px)]',
        );
    });

    // «Виробницт / во» on the 1024 tablet (night smoke, 14.11.2026): a rail
    // label wraps between words only, one type step down and tight, in a rail
    // 4 px wider — measured, «Виробництво» needs 73.7 of the 75 px it gets.
    it('never breaks a rail label inside a word', () => {
        withSession(everything, { rank: 6 });
        renderAt('/panel/overview/today');

        expect(screen.getByTestId('panel-nav').className).toContain('rail:w-[100px]');
        const nav = screen.getByRole('navigation', { name: 'Розділи панелі' });
        const link = within(nav).getByRole('link', { name: 'Виробництво' });
        expect(link.className).toContain('rail:text-xs');
        expect(link.className).toContain('rail:tracking-tight');
        const label = within(link).getByText('Виробництво');
        expect(label.className).toContain('rail:break-normal');
        expect(label.className).not.toMatch(/break-(words|all)/);
    });

    // «Р-27l» (E1): below 780 px of height the section title gives way to the
    // cards, but only to the eye — it stays the page's one h1 at every size.
    // jsdom draws no CSS, so the classes are the contract; the fit run
    // (e2e/p27-overview.spec.ts) measures the drawn box.
    it.each([
        [390, 844],
        [1024, 768],
        [1280, 800],
        [1440, 900],
    ])('keeps the section title as an h1 in the document at %i×%i', (width, height) => {
        const before = { width: window.innerWidth, height: window.innerHeight };
        Object.assign(window, { innerWidth: width, innerHeight: height });
        try {
            withSession(everything, { rank: 6 });
            renderAt('/panel/overview/today');

            const shell = screen
                .getAllByRole('heading', { level: 1, name: 'Огляд' })
                .find((h) => h.className.includes('md:block'));
            expect(shell).toBeDefined();
            const classes = shell?.className.split(/\s+/) ?? [];
            // Visually hidden below 780 px of height, never `display: none`
            // from the tablet up.
            expect(classes).toContain('[@media(max-height:779px)]:md:sr-only');
            expect(classes.filter((c) => /^(md:|\[@media[^\]]*\]:)+hidden$/.test(c))).toEqual([]);
        } finally {
            Object.assign(window, { innerWidth: before.width, innerHeight: before.height });
        }
    });

    it('says a lost link at the foot of the rail, which used to hide it', () => {
        vi.mocked(useDirectorData).mockReturnValue({
            data: { workers: [], materials: [] },
            isLoading: false,
            isError: true,
            isLive: false,
            dataUpdatedAt: 0,
            refetch: vi.fn(),
        } as unknown as ReturnType<typeof useDirectorData>);
        withSession(everything, { rank: 6 });
        renderAt('/panel/overview/today');

        const footer = screen.getByTestId('panel-nav-footer');
        expect(footer.className).not.toContain('rail:hidden');
        const badge = within(footer).getByRole('status');
        expect(badge).toHaveTextContent("Немає зв'язку");
        expect(badge.className).toContain('rail:flex-col');
    });
});

/**
 * «Р-27i», m1: a screen comes from where you pressed — a tab to the right
 * from the right, a section higher in the rail from above — enter-only, keyed
 * by the tab, never on the first paint, never again on a refetch, and not at
 * all under reduced motion.
 */
describe('The panel’s screen entry', () => {
    const SESSION = ['access_control_panel', 'view_all_logs', 'register_workers'];
    const panel = () => screen.getByRole('tabpanel');
    const entryClass = (el: HTMLElement) =>
        [...el.classList].find((name) => name.startsWith('panel-enter-')) ?? null;

    let originalMatchMedia: typeof window.matchMedia;
    beforeEach(() => {
        originalMatchMedia = window.matchMedia;
    });
    afterEach(() => {
        window.matchMedia = originalMatchMedia;
    });

    it('plays nothing on the first paint', () => {
        withSession(SESSION);
        renderAt('/panel/people/list');
        expect(entryClass(panel())).toBeNull();
    });

    it('enters from the side of the pressed tab', async () => {
        const user = userEvent.setup();
        withSession(SESSION);
        renderAt('/panel/people/list');

        await user.click(screen.getByRole('tab', { name: 'Явка' }));
        expect(entryClass(panel())).toBe('panel-enter-right');

        await user.click(screen.getByRole('tab', { name: 'Список' }));
        expect(entryClass(panel())).toBe('panel-enter-left');
    });

    it('enters from above for a section higher in the rail', async () => {
        const user = userEvent.setup();
        withSession(SESSION);
        renderAt('/panel/people/list');

        const rail = screen.getByRole('navigation', { name: 'Розділи панелі' });
        await user.click(within(rail).getByRole('link', { name: 'Огляд' }));
        expect(window.location.pathname).toBe('/panel/overview/today');
        expect(entryClass(panel())).toBe('panel-enter-up');
    });

    it('mounts one screen at a time, a new element per tab', async () => {
        const user = userEvent.setup();
        withSession(SESSION);
        renderAt('/panel/people/list');
        const before = panel();

        await user.click(screen.getByRole('tab', { name: 'Явка' }));
        expect(screen.getAllByRole('tabpanel')).toHaveLength(1);
        expect(panel()).not.toBe(before);
    });

    it('never replays the entry on a refetch', async () => {
        const user = userEvent.setup();
        withSession(SESSION);
        renderAt('/panel/people/list');
        await user.click(screen.getByRole('tab', { name: 'Явка' }));
        const entered = panel();

        // A fresh answer of the director's read, and a render of the shell
        // for a reason of its own (the search opening).
        vi.mocked(useDirectorData).mockReturnValue({
            data: { workers: [], materials: [] },
            isLoading: false,
            isError: false,
            isLive: true,
            dataUpdatedAt: 1,
            refetch: vi.fn(),
        } as unknown as ReturnType<typeof useDirectorData>);
        fireEvent.keyDown(window, { key: 'k', ctrlKey: true });

        // The same element: an animation plays on mount, and nothing remounted.
        expect(panel()).toBe(entered);
        expect(entryClass(panel())).toBe('panel-enter-right');
    });

    it('plays no entry under reduced motion: the first frame is the settled one', async () => {
        window.matchMedia = (query: string) => {
            const list = originalMatchMedia(query);
            Object.defineProperty(list, 'matches', {
                value: query.includes('prefers-reduced-motion'),
            });
            return list;
        };
        const user = userEvent.setup();
        withSession(SESSION);
        renderAt('/panel/people/list');

        await user.click(screen.getByRole('tab', { name: 'Явка' }));
        expect(entryClass(panel())).toBeNull();
        expect(panel().style.transform).toBe('');
    });

    it('keeps the tab row in place across a switch inside the section', async () => {
        const user = userEvent.setup();
        withSession(SESSION);
        renderAt('/panel/people/list');
        const row = screen.getByRole('tablist', { name: 'Розділ «Люди»' });

        await user.click(screen.getByRole('tab', { name: 'Явка' }));
        // The same row: the switch redrew the content, not the strip above it.
        expect(screen.getByRole('tablist', { name: 'Розділ «Люди»' })).toBe(row);
    });
});
