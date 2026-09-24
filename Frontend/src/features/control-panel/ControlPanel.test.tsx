import { render, screen, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ControlPanel from './ControlPanel';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';

vi.mock('@/features/auth/hooks/useManagementSession', () => ({
    useManagementSession: vi.fn(),
}));
vi.mock('@/features/control-panel/sections/useDirectorData', () => ({
    useDirectorData: vi.fn(),
}));
vi.mock('@/features/auth/hooks/useLogout', () => ({ useLogout: () => vi.fn() }));

// The shell is chrome, and every section is its own test file. What this file
// is about is what ControlPanel itself decides: which sections the shell is
// handed, and which one, if any, this person lands on.
vi.mock('@/components/layout/AppShell', () => ({
    default: ({
        title,
        nav,
        children,
    }: {
        title: string;
        nav: { id: string; label: string }[];
        children: ReactNode;
    }) => (
        <div>
            <h1>{title}</h1>
            <ul aria-label="Розділи">
                {nav.map((item) => (
                    <li key={item.id}>{item.label}</li>
                ))}
            </ul>
            {children}
        </div>
    ),
}));
vi.mock('@/features/control-panel/GlobalSearch', () => ({ default: () => null }));
vi.mock('@/features/profile/MyProfileModal', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/widgets/MainTab.tsx', () => ({
    default: () => <div>main-tab-stub</div>,
}));
vi.mock('@/features/control-panel/sections/WarehouseTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/BatteriesTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/QualityTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/PrintersTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/AudioTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/people/PeopleTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/PaymentsTab', () => ({ default: () => null }));
// Not a stub: what «Друк» shows depends entirely on the one prop the panel
// used to leave out, so the mock prints it («Р-1»).
vi.mock('@/features/staff/PrintPanel', () => ({
    default: ({ printFor }: { printFor?: string }) => <div>printFor:{printFor ?? 'undefined'}</div>,
}));
vi.mock('@/features/control-panel/sections/widgets/AuditTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/InstructionsTab', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/SystemTab', () => ({ default: () => null }));

/** What check-session answers for whoever opened the panel. */
function withSession(
    permissions: string[],
    printFor: 'plant' | 'trade' | 'nobody' = 'nobody',
    sections: string[] | null = null,
) {
    vi.mocked(useManagementSession).mockReturnValue({
        isLoading: false,
        isReady: true,
        workerId: '028',
        role: 'post_12',
        rank: 4,
        roleLabel: 'Груп лідер',
        permissions,
        printFor,
        guards: null,
        sections,
    } as unknown as ReturnType<typeof useManagementSession>);
}

beforeEach(() => {
    vi.clearAllMocks();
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
        expect(screen.getByText(/Огляд, Якість, Склад/)).toBeInTheDocument();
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
