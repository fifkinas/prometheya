import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { adminApi, type StaffMember } from '@/api/admin.api';
import { NetworkError } from '@/api/client';
import { directorKeys } from '@/api/queryKeys';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';

import PanelApp from './PanelApp';

/**
 * «Люди › Список» for a reader without the panel's door («Ж-12»). The HR
 * officer's list went empty by itself on 18.12.2026 at 13:05 («А де усі?»)
 * while the server answered 200: the panel and the list read the dashboard
 * under one key with two query functions, the panel's answering null, and
 * TanStack Query refetched with whichever of the two had rendered last.
 *
 * Nothing about the read is mocked here but the network: the real
 * `useDirectorData` on a real client, under the real `PanelApp`, so both
 * readers exist as they do in the browser.
 */

vi.mock('@/features/auth/hooks/useManagementSession', () => ({
    useManagementSession: vi.fn(),
}));
vi.mock('@/features/auth/hooks/useLogout', () => ({ useLogout: () => vi.fn() }));
vi.mock('@/features/control-panel/useOpenTrialCount', () => ({
    useOpenTrialCount: vi.fn(() => 0),
}));
vi.mock('@/features/control-panel/useUnreadRequestCount', () => ({
    useUnreadRequestCount: vi.fn(() => 0),
}));
vi.mock('@/features/control-panel/sections/widgets/WorkerRequestsPanel', () => ({
    default: () => null,
}));
vi.mock('@/features/control-panel/GlobalSearch', () => ({ default: () => null }));
vi.mock('@/features/control-panel/changes/useChanges', () => ({
    useChanges: vi.fn(() => ({ data: undefined })),
    useMarkChangesSeen: vi.fn(() => ({ mutate: vi.fn(), isPending: false })),
}));
vi.mock('@/features/profile/MyProfileModal', () => ({ default: () => null }));
// The list itself is its own test file; here it names the people it was handed.
vi.mock('@/features/control-panel/sections/people/PeopleRoster', () => ({
    default: ({ workers }: { workers: StaffMember[] | null }) => (
        <ul aria-label="roster">
            {(workers ?? []).map((worker) => (
                <li key={worker.id}>{worker.full_name}</li>
            ))}
        </ul>
    ),
}));
// The panel's minute clock, turned by the test. A tick is what the minute
// does on the floor: one more render of `PanelApp`, and nothing else. The
// instant stays put, so a run at midnight does not turn the day under it.
const clock = vi.hoisted(() => ({ tick: () => {} }));
vi.mock('./panelDay', async (importOriginal) => {
    const actual = await importOriginal<typeof import('./panelDay')>();
    const { useEffect, useState } = await import('react');
    return {
        ...actual,
        useMinuteClock: () => {
            const [now, setNow] = useState(() => new Date());
            useEffect(() => {
                clock.tick = () => setNow((last) => new Date(last.getTime()));
            }, []);
            return now;
        },
    };
});
vi.mock('@/api/admin.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/admin.api')>();
    return { ...actual, adminApi: { ...actual.adminApi, getStaff: vi.fn() } };
});
vi.mock('@/api/director.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/director.api')>();
    return {
        ...actual,
        directorApi: {
            ...actual.directorApi,
            getLiveShifts: vi.fn(() => Promise.resolve([])),
            getAnalytics: vi.fn(() => Promise.resolve(null)),
            getLiveAttendance: vi.fn(() => Promise.resolve([])),
            getPhasesAnalytics: vi.fn(() => Promise.resolve([])),
            getMaterials: vi.fn(() => Promise.resolve([])),
            getSpecs: vi.fn(() => Promise.resolve([])),
        },
    };
});

/** The dashboard socket, driven by the test: the server's `dashboard_update` push. */
class FakeSocket {
    static instances: FakeSocket[] = [];
    onopen: (() => void) | null = null;
    onmessage: ((event: { data: string }) => void) | null = null;
    onclose: (() => void) | null = null;
    onerror: (() => void) | null = null;

    constructor() {
        FakeSocket.instances.push(this);
    }

    send() {}

    close() {
        this.onclose?.();
    }

    receive(message: unknown) {
        act(() => this.onmessage?.({ data: JSON.stringify(message) }));
    }
}

/** The HR bundle `hr` as the plant holds it: «Люди» without the panel's door. */
const HR_BUNDLE = [
    'answer_staff_requests',
    'archive_workers',
    'assign_roles',
    'download_excel',
    'export_salary',
    'lead_everyone',
    'manage_pay_rates',
    'manage_posts',
    'merge_workers',
    'override_attendance',
    'register_workers',
    'view_all_logs',
    'view_own_logs',
];

function withSession(permissions: string[]) {
    vi.mocked(useManagementSession).mockReturnValue({
        isLoading: false,
        isReady: true,
        workerId: '041',
        fullName: 'Кадровичка Ольга',
        isExternal: false,
        role: 'hr',
        rank: 4,
        roleLabel: 'Кадри',
        permissions,
        printFor: 'nobody',
        printRole: null,
        guards: null,
        sections: null,
        mayEndTrial: false,
        askedAboutTrials: false,
    } as unknown as ReturnType<typeof useManagementSession>);
}

const person = (id: number, fullName: string) =>
    ({
        id,
        unique_code: String(id).padStart(3, '0'),
        full_name: fullName,
        specialization: '',
        system_role: 'worker',
        is_hidden: false,
    }) as StaffMember;

const PLANT = [person(1, 'Бондар Іван'), person(2, 'Коваль Марія')];

let client: QueryClient;

function renderList() {
    window.history.replaceState(null, '', '/panel/people/list');
    return render(
        <QueryClientProvider client={client}>
            <BrowserRouter>
                <Routes>
                    <Route path="/panel/*" element={<PanelApp />} />
                </Routes>
            </BrowserRouter>
        </QueryClientProvider>,
    );
}

/** The names the list was handed, in its order. */
const rows = () =>
    within(screen.getByRole('list', { name: 'roster' }))
        .queryAllByRole('listitem')
        .map((item) => item.textContent);

/** Every read in flight has come back. */
const settled = () => waitFor(() => expect(client.isFetching()).toBe(0));

beforeEach(() => {
    vi.clearAllMocks();
    FakeSocket.instances = [];
    vi.stubGlobal('WebSocket', FakeSocket);
    window.localStorage.clear();
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.mocked(adminApi.getStaff).mockResolvedValue(PLANT);
});

afterEach(() => {
    vi.unstubAllGlobals();
    client.clear();
    window.history.replaceState(null, '', '/');
});

describe('«Люди › Список» for a reader without the panel’s door', () => {
    it('keeps its rows when the people keys are invalidated', async () => {
        withSession(HR_BUNDLE);
        renderList();
        expect(await screen.findByText('Бондар Іван')).toBeInTheDocument();
        await settled();
        act(() => clock.tick());

        // What «Зареєструвати», «Архівувати» and a merge do after a save.
        await act(() => client.invalidateQueries({ queryKey: directorKeys.all }));
        await settled();

        expect(rows()).toEqual(['Бондар Іван', 'Коваль Марія']);
        expect(adminApi.getStaff).toHaveBeenCalledTimes(2);
    });

    it('keeps its rows when the server pushes «dashboard_update»', async () => {
        withSession(HR_BUNDLE);
        renderList();
        expect(await screen.findByText('Бондар Іван')).toBeInTheDocument();
        await settled();

        // The list's own reader holds view_all_logs, so it opened the socket.
        const socket = FakeSocket.instances.at(-1);
        expect(socket).toBeDefined();
        socket?.receive({ type: 'subscribed' });
        act(() => clock.tick());
        socket?.receive({ type: 'dashboard_update', reason: 'attendance' });
        await settled();

        expect(rows()).toEqual(['Бондар Іван', 'Коваль Марія']);
        expect(adminApi.getStaff).toHaveBeenCalledTimes(2);
    });

    it('says a failed read as a failure, with the cause and a retry', async () => {
        const user = userEvent.setup();
        vi.mocked(adminApi.getStaff).mockRejectedValueOnce(
            new NetworkError("Помилка з'єднання з сервером. Перевірте підключення."),
        );
        withSession(HR_BUNDLE);
        renderList();

        expect(await screen.findByText('Не вдалося завантажити список людей')).toBeInTheDocument();
        expect(
            screen.getByText("Помилка з'єднання з сервером. Перевірте підключення."),
        ).toBeInTheDocument();
        expect(screen.queryByRole('list', { name: 'roster' })).not.toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Спробувати ще раз' }));

        expect(await screen.findByText('Бондар Іван')).toBeInTheDocument();
        expect(screen.queryByText('Не вдалося завантажити список людей')).not.toBeInTheDocument();
    });

    it('keeps an empty answer an empty list, not a failure', async () => {
        vi.mocked(adminApi.getStaff).mockResolvedValue([]);
        withSession(HR_BUNDLE);
        renderList();

        expect(await screen.findByRole('list', { name: 'roster' })).toBeInTheDocument();
        await settled();
        expect(rows()).toEqual([]);
        expect(screen.queryByText('Не вдалося завантажити список людей')).not.toBeInTheDocument();
    });
});

describe('«Люди › Список» behind the panel’s door', () => {
    it('says a failed read as a failure there too', async () => {
        vi.mocked(adminApi.getStaff).mockRejectedValueOnce(
            new NetworkError("Сервер не відповідає. Перевірте зв'язок і спробуйте ще раз."),
        );
        withSession(['access_control_panel', 'view_all_logs', 'register_workers']);
        renderList();

        expect(await screen.findByText('Не вдалося завантажити список людей')).toBeInTheDocument();
        expect(
            screen.getByText("Сервер не відповідає. Перевірте зв'язок і спробуйте ще раз."),
        ).toBeInTheDocument();
        expect(screen.queryByRole('list', { name: 'roster' })).not.toBeInTheDocument();
    });
});
