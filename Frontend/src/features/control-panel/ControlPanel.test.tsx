import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import ControlPanel from './ControlPanel';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';
import { useOpenTrialCount } from '@/features/control-panel/useOpenTrialCount';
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

// The shell is chrome, and every section is its own test file. What this file
// is about is what ControlPanel itself decides: which sections the shell is
// handed, and which one, if any, this person lands on.
vi.mock('@/components/layout/AppShell', () => ({
    default: ({
        title,
        nav,
        userName,
        isExternal,
        children,
    }: {
        title: string;
        nav: { id: string; label: string; badge?: number; dot?: boolean }[];
        userName: string;
        isExternal?: boolean;
        children: ReactNode;
    }) => (
        <div>
            <h1>{title}</h1>
            {/* The two values the shell's cabinet link and corner read («У-1»). */}
            <p>
                shell:{userName}:{isExternal ? 'external' : 'staff'}
            </p>
            <ul aria-label="Розділи">
                {nav.map((item) => (
                    <li key={item.id}>
                        {item.label}
                        {item.badge ? ` · ${item.badge}` : ''}
                        {item.dot ? ' · нове' : ''}
                    </li>
                ))}
            </ul>
            {children}
        </div>
    ),
}));
vi.mock('@/features/control-panel/GlobalSearch', () => ({ default: () => null }));
// «Нововведення» («Ю»): the read is a plain value here; the strip and the
// marks are drawn from it for real.
vi.mock('@/features/control-panel/changes/useChanges', () => ({
    useChanges: vi.fn(() => ({ data: undefined })),
    useMarkChangesSeen: vi.fn(),
}));
vi.mock('@/features/control-panel/sections/ChangesTab', () => ({
    default: () => <div>changes-tab-stub</div>,
}));
vi.mock('@/features/profile/MyProfileModal', () => ({ default: () => null }));
// «Схема залу» on «Виробництво» lives inside the tab; the stub only says
// whether the panel handed the tab the way to it.
vi.mock('@/features/control-panel/sections/widgets/MainTab.tsx', () => ({
    default: ({ openScheme }: { openScheme?: () => void }) => (
        <>
            <div>main-tab-stub</div>
            {openScheme && (
                <button type="button" onClick={openScheme}>
                    open-scheme
                </button>
            )}
        </>
    ),
}));
vi.mock('@/features/control-panel/sections/WarehouseTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/BatteriesTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/QualityTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/PrintersTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/AudioTab', () => ({ default: () => null }));
// The person «Люди» was asked to open, and nothing else of the section.
vi.mock('@/features/control-panel/sections/people/PeopleTab', () => ({
    default: ({ focusWorkerId }: { focusWorkerId: number | null }) => (
        <p>people-tab:{String(focusWorkerId)}</p>
    ),
}));
vi.mock('@/features/control-panel/sections/PaymentsTab', () => ({ default: () => null }));
// Not a stub: what «Друк» shows depends entirely on the one prop the panel
// used to leave out, so the mock prints it («Р-1»).
vi.mock('@/features/staff/PrintPanel', () => ({
    default: ({ printFor }: { printFor?: string }) => <div>printFor:{printFor ?? 'undefined'}</div>,
}));
vi.mock('@/features/control-panel/sections/widgets/AuditTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/InstructionsTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/SystemTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/OrdersTab', () => ({ default: () => null }));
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
    printFor: 'plant' | 'trade' | 'nobody' = 'nobody',
    sections: string[] | null = null,
    askedAboutTrials = false,
    isExternal = false,
    rank = 4,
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

/**
 * «Відкриває панель керування» opens the door and nothing behind it: every
 * section in NAV carries a right of its own. Somebody handed the panel right
 * alone — which is exactly how the panel is given out, per person (owner
 * decision 26, 12.09.2026) — used to land on «Огляд» drawn out of an empty nav
 * and read the blank page as a broken build («Л-2d», fix 5).
 */
describe('ControlPanel with no section open', () => {
    it('says the panel opened and that each section needs its own right', () => {
        withSession(['access_control_panel']);
        render(<ControlPanel />);

        expect(
            screen.getByText('Панель відкрито, але жоден розділ вам не доступний'),
        ).toBeInTheDocument();
        // The sections are named, so the person can ask for the one they came
        // for instead of asking why the screen is empty.
        expect(screen.getByText(/Огляд, Виробництво, Якість, Склад/)).toBeInTheDocument();
        expect(screen.getByText(/Попросіть директора/)).toBeInTheDocument();
    });

    it('draws no section behind the sentence', () => {
        // The fallback used to be `?? 'main'`, which mounted «Огляд» under an
        // empty nav: a screen with no way back and every request refused.
        withSession(['access_control_panel']);
        render(<ControlPanel />);

        expect(screen.queryByText('main-tab-stub')).not.toBeInTheDocument();
    });

    it('opens on the first section this person actually holds', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        render(<ControlPanel />);

        expect(screen.getByText('main-tab-stub')).toBeInTheDocument();
        expect(
            screen.queryByText('Панель відкрито, але жоден розділ вам не доступний'),
        ).not.toBeInTheDocument();
    });
});

/**
 * The order partner from Dnipro («У-1») opens the panel with
 * `access_control_panel` and `manage_orders` alone: the panel hands its reads
 * his rights so it asks the server nothing it would refuse, names him from the
 * session, and offers him no worker's cabinet.
 */
describe('ControlPanel for an outside partner', () => {
    const rights = ['access_control_panel', 'manage_orders'];

    it("hands the panel's reads the session's own rights", () => {
        withSession(rights, 'nobody', ['orders'], false, true);
        render(<ControlPanel />);

        expect(useDirectorData).toHaveBeenCalledWith('028', expect.any(String), rights, false);
    });

    // The roster is empty for him (no view_all_logs), so the name comes from
    // the session; the shell drops «Кабінет працівника» on the flag
    // (Sidebar.test pins the link itself).
    it('names him from the session and tells the shell he is not staff', () => {
        withSession(rights, 'nobody', ['orders'], false, true);
        render(<ControlPanel />);

        expect(screen.getByText('shell:Партнер Із Дніпра:external')).toBeInTheDocument();
    });
});

/**
 * The programmer holds `print_for_others` and `view_all_logs`, so the server
 * answers «plant» — and the panel's «Друк» tab told him his post had no trade.
 * The panel mounted the tab without the flag and the closed default did the
 * rest; nothing on the server was wrong («Р-1», the owner's screenshot of
 * 20.09.2026).
 */
describe('ControlPanel and the print tab', () => {
    it("hands the print tab the server's own reach", () => {
        withSession(['access_control_panel', 'print_labels', 'print_for_others'], 'plant');
        render(<ControlPanel />);

        expect(screen.getByText('printFor:plant')).toBeInTheDocument();
    });

    it('passes «nobody» through unchanged for a post with no trade', () => {
        withSession(['access_control_panel', 'print_labels'], 'nobody');
        render(<ControlPanel />);

        expect(screen.getByText('printFor:nobody')).toBeInTheDocument();
    });
});

/**
 * The group leader's panel, narrowed in the database to three sections
 * («Р-16», 24.09.2026). Her bundle still holds view_all_logs — the foreman's
 * panel needs it — so the rights alone would draw «Люди» and «Батареї» too.
 */
describe('ControlPanel narrowed to a list of sections', () => {
    const LEADER = [
        'access_control_panel',
        'view_all_logs',
        'manage_printers',
        'view_action_logs',
        'print_labels',
    ];

    it('draws only the sections on the list', () => {
        withSession(LEADER, 'nobody', ['main', 'printers', 'audit']);
        render(<ControlPanel />);

        const nav = within(screen.getByRole('list', { name: 'Розділи' }));
        expect(nav.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
            'Огляд',
            'Принтери',
            'Журнал',
        ]);
    });

    it('never widens past the rights: a listed section without its right stays hidden', () => {
        withSession(['access_control_panel', 'view_all_logs'], 'nobody', ['main', 'printers']);
        render(<ControlPanel />);

        const nav = within(screen.getByRole('list', { name: 'Розділи' }));
        expect(nav.queryByText('Принтери')).not.toBeInTheDocument();
        expect(screen.getByText('main-tab-stub')).toBeInTheDocument();
    });

    it('falls back to every section the rights allow when the list is absent', () => {
        withSession(LEADER);
        render(<ControlPanel />);

        const nav = within(screen.getByRole('list', { name: 'Розділи' }));
        expect(nav.getByText('Люди')).toBeInTheDocument();
        expect(nav.getByText('Батареї')).toBeInTheDocument();
    });
});

/**
 * «Р-17», owner 20.09.2026: the trial question reaches «Груп лідер» and
 * «Керівник зміни» in the control panel too — as a count on «Люди», where the
 * list of questions lives.
 */
describe('ControlPanel and the open trial questions', () => {
    const LEAD = ['access_control_panel', 'view_all_logs', 'register_workers'];

    it('counts the open questions on «Люди» for the ranks they are put to', () => {
        vi.mocked(useOpenTrialCount).mockReturnValue(2);
        withSession(LEAD, 'nobody', null, true);
        render(<ControlPanel />);

        const nav = within(screen.getByRole('list', { name: 'Розділи' }));
        expect(nav.getByText('Люди · 2')).toBeInTheDocument();
        expect(useOpenTrialCount).toHaveBeenLastCalledWith(true);
    });

    it('asks nothing for somebody the question is not put to', () => {
        withSession(LEAD, 'nobody', null, false);
        render(<ControlPanel />);

        expect(useOpenTrialCount).toHaveBeenLastCalledWith(false);
    });

    it('asks nothing without the right that opens the list in «Люди»', () => {
        withSession(['access_control_panel', 'view_all_logs'], 'nobody', null, true);
        render(<ControlPanel />);

        expect(useOpenTrialCount).toHaveBeenLastCalledWith(false);
    });
});

/**
 * «Відкрити картку» on the personnel board («И-6») lands here as
 * `?worker=<id>`: «Люди» opens with that person, the way a search hit does,
 * and the parameter leaves the address.
 */
describe('ControlPanel opened for one person', () => {
    afterEach(() => {
        window.history.replaceState(null, '', '/');
    });

    it('opens «Люди» on the person named in the address, once', () => {
        window.history.replaceState(null, '', '/control-panel?worker=57');
        withSession(['access_control_panel', 'view_all_logs']);
        render(<ControlPanel />);

        expect(screen.getByText('people-tab:57')).toBeInTheDocument();
        expect(window.location.search).toBe('');
    });

    it('ignores a parameter that is not a worker id', () => {
        window.history.replaceState(null, '', '/control-panel?worker=abc');
        withSession(['access_control_panel', 'view_all_logs']);
        render(<ControlPanel />);

        expect(screen.queryByText(/people-tab:/)).not.toBeInTheDocument();
    });
});

/**
 * «Розподіл» («И-6e»): the personnel board as a section, opened by rank and
 * not by a right — the shift lead (5) and up. A tab remembered by somebody
 * below falls back like any section the session cannot see.
 */
describe('ControlPanel and «Розподіл»', () => {
    const rights = ['access_control_panel', 'view_all_logs'];
    const remember = (tab: string) =>
        window.localStorage.setItem('director_active_tab', JSON.stringify(tab));

    it('offers the section right of «Люди» from rank 5 and draws the board inside', async () => {
        remember('personnel');
        withSession(rights, 'nobody', null, false, false, 5);
        render(<ControlPanel />);

        const labels = within(screen.getByRole('list', { name: 'Розділи' }))
            .getAllByRole('listitem')
            .map((item) => item.textContent);
        expect(labels.indexOf('Розподіл')).toBe(labels.indexOf('Люди') + 1);
        expect(await screen.findByText('personnel-board:embedded')).toBeInTheDocument();
    });

    it('opens «Люди» on the person when the board asks for his card', async () => {
        const user = userEvent.setup();
        remember('personnel');
        withSession(rights, 'nobody', null, false, false, 5);
        render(<ControlPanel />);

        await user.click(await screen.findByRole('button', { name: 'open-card-31' }));

        expect(screen.getByText('people-tab:31')).toBeInTheDocument();
        expect(screen.queryByText('personnel-board:embedded')).not.toBeInTheDocument();
    });

    it('is absent at rank 4, and a remembered «Розподіл» falls back to the first section', () => {
        remember('personnel');
        withSession(rights, 'nobody', null, false, false, 4);
        render(<ControlPanel />);

        expect(
            within(screen.getByRole('list', { name: 'Розділи' })).queryByText('Розподіл'),
        ).not.toBeInTheDocument();
        expect(screen.queryByText(/personnel-board/)).not.toBeInTheDocument();
        expect(screen.getByText('main-tab-stub')).toBeInTheDocument();
    });

    it('leaves `panel-personnel` to the shell and gives the section an id of its own', async () => {
        remember('personnel');
        withSession(rights, 'nobody', null, false, false, 5);
        const { container } = render(<ControlPanel />);

        await screen.findByText('personnel-board:embedded');
        expect(container.querySelector('#panel-personnel')).toBeNull();
        expect(container.querySelector('#section-personnel')).not.toBeNull();
    });
});

/**
 * «Схема залу» on «Виробництво» («Я-2») lands as `?mode=scheme`: «Розподіл»
 * opens in its «Схема» mode, and the parameter leaves the address.
 */
describe('ControlPanel opened for the hall scheme', () => {
    afterEach(() => {
        window.history.replaceState(null, '', '/');
        window.localStorage.removeItem('director_active_tab');
    });

    it('opens «Розподіл» in «Схема» from the address, once', async () => {
        window.history.replaceState(null, '', '/control-panel?mode=scheme');
        withSession(['access_control_panel', 'view_all_logs'], 'nobody', null, false, false, 5);
        render(<ControlPanel />);

        expect(await screen.findByText('personnel-board:embedded')).toBeInTheDocument();
        expect(screen.getByText('board-mode:scheme')).toBeInTheDocument();
        expect(window.location.search).toBe('');
    });

    it('opens no board from `?mode=scheme` below rank 5', async () => {
        window.history.replaceState(null, '', '/control-panel?mode=scheme');
        withSession(['access_control_panel', 'view_all_logs'], 'nobody', null, false, false, 4);
        render(<ControlPanel />);

        await waitFor(() => expect(screen.queryByText(/Завантажуємо панель/)).toBeNull());
        expect(screen.queryByText('personnel-board:embedded')).not.toBeInTheDocument();
        expect(screen.queryByText('board-mode:scheme')).not.toBeInTheDocument();
    });

    it('switches to «Розподіл» in «Схема» from «Схема залу», without a page load', async () => {
        withSession(['access_control_panel', 'view_all_logs'], 'nobody', null, false, false, 5);
        render(<ControlPanel />);

        fireEvent.click(await screen.findByRole('button', { name: 'open-scheme' }));

        expect(await screen.findByText('personnel-board:embedded')).toBeInTheDocument();
        expect(screen.getByText('board-mode:scheme')).toBeInTheDocument();
    });

    it('hands «Виробництво» no «Схема залу» below rank 5', () => {
        withSession(['access_control_panel', 'view_all_logs'], 'nobody', null, false, false, 4);
        render(<ControlPanel />);

        expect(screen.getByText('main-tab-stub')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'open-scheme' })).not.toBeInTheDocument();
    });

    it('leaves the board to its remembered mode without the parameter', async () => {
        window.localStorage.setItem('director_active_tab', JSON.stringify('personnel'));
        withSession(['access_control_panel', 'view_all_logs'], 'nobody', null, false, false, 5);
        render(<ControlPanel />);

        expect(await screen.findByText('board-mode:remembered')).toBeInTheDocument();
    });
});

/**
 * «Нововведення» for everybody but the director («Ю», decision 5): the card
 * above every section is gone; a section a recent change is about says «нове»
 * on its tab and one line inside, and «Прочитано» reads the whole list.
 */
describe('ControlPanel and «Нововведення»', () => {
    const recent = (hoursAgo: number) => new Date(Date.now() - hoursAgo * 3_600_000).toISOString();

    afterEach(() => window.localStorage.removeItem('director_active_tab'));

    it('marks the section a recent change is about, and no other', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        withChanges([entry(recent(1), 'people', 'Люди: нова кнопка.')]);
        render(<ControlPanel />);

        const nav = screen.getByRole('list', { name: 'Розділи' });
        expect(within(nav).getByText('Люди · нове')).toBeInTheDocument();
        expect(within(nav).getByText('Огляд')).toBeInTheDocument();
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
        render(<ControlPanel />);

        expect(screen.queryByText(/· нове/)).not.toBeInTheDocument();
        expect(screen.queryByText(/Нове у цьому розділі/)).not.toBeInTheDocument();
    });

    it('marks nothing for a change outside the panel', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        withChanges([entry(recent(1), 'station', 'Екран стола: нове.')]);
        render(<ControlPanel />);

        expect(screen.queryByText(/· нове/)).not.toBeInTheDocument();
    });

    it('says the newest line inside the section and reads the whole list on «Прочитано»', () => {
        const newestOfAll = recent(0.5);
        withSession(['access_control_panel', 'view_all_logs']);
        withChanges([
            entry(newestOfAll, 'people', 'Люди: зовсім нове.'),
            entry(recent(1), 'main', 'Огляд: новий рядок.'),
            entry(recent(3), 'main', 'Огляд: старіший рядок.'),
        ]);
        render(<ControlPanel />);

        expect(screen.getByText('Огляд: новий рядок.')).toBeInTheDocument();
        expect(screen.queryByText('Огляд: старіший рядок.')).not.toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'ще 1' }));
        expect(screen.getByText('Огляд: старіший рядок.')).toBeInTheDocument();
        // Another section's line is not drawn here.
        expect(screen.queryByText('Люди: зовсім нове.')).not.toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: 'Прочитано' }));
        expect(markSeen).toHaveBeenCalledWith(newestOfAll);
    });

    it('draws no «Нововведення» card above the sections any more', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        withChanges([entry(recent(1), 'people', 'Люди: нова кнопка.')]);
        render(<ControlPanel />);

        expect(screen.queryByRole('heading', { name: 'Нововведення' })).not.toBeInTheDocument();
        expect(screen.queryByText(/Що змінилося на сайті/)).not.toBeInTheDocument();
    });

    it('shows the version at the bottom for everybody with the panel', () => {
        withSession(['access_control_panel', 'view_all_logs']);
        withChanges([], null, '1.02.07');
        render(<ControlPanel />);

        expect(screen.getByText('Версія 1.02.07')).toBeInTheDocument();
    });

    it('opens the «Нововведення» section at rank 6 and hides it at rank 5', () => {
        withSession(['access_control_panel', 'view_all_logs'], 'nobody', null, false, false, 5);
        const { unmount } = render(<ControlPanel />);
        expect(
            within(screen.getByRole('list', { name: 'Розділи' })).queryByText('Нововведення'),
        ).not.toBeInTheDocument();
        unmount();

        window.localStorage.setItem('director_active_tab', JSON.stringify('changes'));
        withSession(['access_control_panel', 'view_all_logs'], 'nobody', null, false, false, 6);
        render(<ControlPanel />);
        expect(
            within(screen.getByRole('list', { name: 'Розділи' })).getByText('Нововведення'),
        ).toBeInTheDocument();
        expect(screen.getByText('changes-tab-stub')).toBeInTheDocument();
    });
});
