import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { adminApi, type StaffMember } from '@/api/admin.api';
import { NetworkError } from '@/api/client';
import { directorKeys } from '@/api/queryKeys';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import PersonPage from '@/features/people/PersonPage';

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
// The list itself is its own test file; here it names the people it was handed
// and says whether the panel offered the badge sheet.
vi.mock('@/features/control-panel/sections/people/PeopleRoster', () => ({
    default: ({
        workers,
        canPrintBadges,
        onOpenPhotoOnly,
    }: {
        workers: StaffMember[] | null;
        canPrintBadges: boolean;
        onOpenPhotoOnly?: (workerId: number) => void;
    }) => (
        <ul
            aria-label="roster"
            data-badge-sheet={String(canPrintBadges)}
            data-photo-only={String(onOpenPhotoOnly !== undefined)}
        >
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

/**
 * The HR bundle `hr` as the plant holds it: «Люди» without the panel's door.
 * `assign_roles` left it with «Ж-13» (P-239, migration f5a2c8e1d473), and
 * `view_people_logs` came with «Ж-14» (migration a7c4e2f9d318),
 * `edit_any_photo` with «Ж-16b» (migration b9d5f3a1c7e2).
 */
const HR_BUNDLE = [
    'answer_staff_requests',
    'archive_workers',
    'download_excel',
    'edit_any_photo',
    'export_salary',
    'lead_everyone',
    'manage_pay_rates',
    'manage_posts',
    'merge_workers',
    'override_attendance',
    'register_workers',
    'view_all_logs',
    'view_own_logs',
    'view_people_logs',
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

function renderList(path = '/panel/people/list') {
    window.history.replaceState(null, '', path);
    return render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>
                    <BrowserRouter>
                        <Routes>
                            {/* The person page as `App.tsx` lends it to the panel. */}
                            <Route
                                path="/panel/*"
                                element={
                                    <PanelApp
                                        renderPerson={(workerId) => (
                                            <PersonPage workerId={workerId} inPanel />
                                        )}
                                    />
                                }
                            />
                        </Routes>
                    </BrowserRouter>
                </ConfirmProvider>
            </ToastProvider>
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

/**
 * «Ж-13» (P-239): the HR officer after `assign_roles` left her bundle. The
 * tabs of «Люди» she sees ask the server for nothing behind a right she does
 * not hold. Every request is recorded at `fetch`;
 * the patterns below are the routes behind `assign_roles` (the bundle list,
 * a person's rights, the single right, «Повернути права посади», the role).
 * The per-person journal left this list with «Ж-14»: she reads it on
 * `view_people_logs` (the block below).
 */
describe('the HR officer’s screens after «Ж-13»', () => {
    const REFUSED_TO_HER = [
        /\/api\/v1\/admin\/roles(\?|$)/,
        /\/api\/v1\/admin\/worker\/\d+\/permissions/,
        /\/api\/v1\/admin\/worker\/\d+\/rights/,
        /\/api\/v1\/admin\/worker\/\d+\/role$/,
        // «Ж-16c»: the table's sign-in means, refused without the panel's door.
        /\/api\/v1\/admin\/worker\/\d+\/(station-pin|badge)$/,
        /\/api\/v1\/admin\/badges\/sheet/,
    ];
    let requested: string[];

    beforeEach(() => {
        requested = [];
        vi.stubGlobal(
            'fetch',
            vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
                const url =
                    typeof input === 'string'
                        ? input
                        : input instanceof URL
                          ? input.href
                          : input.url;
                requested.push(`${init?.method ?? 'GET'} ${url}`);
                return Promise.resolve(
                    new Response(JSON.stringify({ status: 'success', data: [] }), {
                        status: 200,
                        headers: { 'Content-Type': 'application/json' },
                    }),
                );
            }),
        );
    });

    const refused = () =>
        requested.filter((line) => REFUSED_TO_HER.some((pattern) => pattern.test(line)));

    it('opens every tab of «Люди» she sees: list, registration, archive, internships', async () => {
        const user = userEvent.setup();
        withSession(HR_BUNDLE);
        renderList();

        expect(await screen.findByText('Бондар Іван')).toBeInTheDocument();
        await settled();
        const tabs = screen.getAllByRole('tab').map((tab) => tab.textContent ?? '');
        for (const name of tabs) {
            await user.click(screen.getByRole('tab', { name }));
            await settled();
        }

        expect(tabs).toEqual(expect.arrayContaining(['Список', 'Стажування']));
        expect(requested).toEqual(expect.arrayContaining(['GET /api/v1/admin/trainee-promotions']));
        // What it asked for on 18.12.2026, each behind a right she holds:
        // trainee-promotions (register_workers), pay-rates and payments
        // (export_salary), specializations/manage and post-requests
        // (manage_posts). The card's own walk is in PersonPageBody.test.tsx.
        expect(refused()).toEqual([]);
    });

    it('offers the badge sheet to the floor’s keeper and not to her («Ж-16c»)', async () => {
        withSession(HR_BUNDLE);
        const { unmount } = renderList();
        expect(await screen.findByRole('list', { name: 'roster' })).toHaveAttribute(
            'data-badge-sheet',
            'false',
        );
        unmount();

        withSession([...HR_BUNDLE, 'access_control_panel']);
        renderList();
        expect(await screen.findByRole('list', { name: 'roster' })).toHaveAttribute(
            'data-badge-sheet',
            'true',
        );
    });
});

/**
 * «Ж-16b» (24.12.2026): the HR officer changes anybody's photograph and opens
 * nothing else about a person the roster hides. The page is the real one;
 * every request is recorded, and none may name such a person.
 */
describe('the card of a person the roster hides from the HR officer («Ж-16b»)', () => {
    const HIDDEN = {
        id: 9,
        full_name: 'Прихований Тарас',
        post_label: 'Програміст',
        photo_version: null,
    };
    let requested: string[];
    let photoOnly: () => Response;

    const json = (body: unknown, status = 200) =>
        new Response(JSON.stringify(body), {
            status,
            headers: { 'Content-Type': 'application/json' },
        });

    beforeEach(() => {
        requested = [];
        photoOnly = () => json({ status: 'success', data: [HIDDEN] });
        vi.stubGlobal(
            'fetch',
            vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
                const url =
                    typeof input === 'string'
                        ? input
                        : input instanceof URL
                          ? input.href
                          : input.url;
                requested.push(`${init?.method ?? 'GET'} ${url}`);
                return Promise.resolve(
                    url.includes('/people/photo-only')
                        ? photoOnly()
                        : json({ status: 'success', data: [] }),
                );
            }),
        );
    });

    /** The photo part and nothing of the whole card. */
    const expectPhotoAlone = async (name: string, post: string, id: number) => {
        expect(await screen.findByRole('heading', { level: 1, name })).toBeInTheDocument();
        expect(screen.getByText(post)).toBeInTheDocument();
        expect(screen.getByText('Вам доступна лише зміна фото цієї людини.')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Додати фото' })).toBeInTheDocument();
        await settled();
        expect(screen.queryByRole('tablist', { name: 'Про людину' })).not.toBeInTheDocument();
        expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
        expect(screen.queryByText(/№/)).not.toBeInTheDocument();
        expect(requested.filter((line) => line.includes(`/${String(id)}`))).toEqual([]);
    };

    it('draws a hidden person by the photo-only list, even when the roster names them', async () => {
        vi.mocked(adminApi.getStaff).mockResolvedValue([
            ...PLANT,
            { ...person(9, 'Прихований Тарас'), is_hidden: true },
        ]);
        withSession(HR_BUNDLE);
        renderList('/panel/people/9');

        await expectPhotoAlone('Прихований Тарас', 'Програміст', 9);
    });

    // That card holds acts the server accepts from her, a day's reset among
    // them, and no other screen has the reset: closing it would take them away.
    it('leaves the card of a visible person of her own rank whole, with the photo on it', async () => {
        vi.mocked(adminApi.getStaff).mockResolvedValue([
            ...PLANT,
            { ...person(8, 'Лідер Групи'), specialization: 'director', role_rank: 4 },
        ]);
        withSession(HR_BUNDLE);
        renderList('/panel/people/8');

        expect(await screen.findByRole('tablist', { name: 'Про людину' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Додати фото' })).toBeInTheDocument();
        expect(
            screen.queryByText('Вам доступна лише зміна фото цієї людини.'),
        ).not.toBeInTheDocument();
    });

    it('leaves the card of a person below her whole', async () => {
        withSession(HR_BUNDLE);
        renderList('/panel/people/1');

        expect(await screen.findByRole('tablist', { name: 'Про людину' })).toBeInTheDocument();
        expect(
            screen.queryByText('Вам доступна лише зміна фото цієї людини.'),
        ).not.toBeInTheDocument();
    });

    it('says a refused list as a refusal, not as somebody else’s card', async () => {
        photoOnly = () => json({ detail: 'Недостатньо прав' }, 403);
        vi.mocked(adminApi.getStaff).mockResolvedValue([
            { ...person(9, 'Прихований Тарас'), is_hidden: true },
        ]);
        withSession(HR_BUNDLE);
        renderList('/panel/people/9');

        expect(await screen.findByText(/Недостатньо прав/)).toBeInTheDocument();
        expect(screen.queryByRole('tablist', { name: 'Про людину' })).not.toBeInTheDocument();
    });

    it('asks for the list on the right alone', async () => {
        withSession(HR_BUNDLE.filter((right) => right !== 'edit_any_photo'));
        renderList();

        expect(await screen.findByRole('list', { name: 'roster' })).toHaveAttribute(
            'data-photo-only',
            'false',
        );
        await settled();
        expect(requested.filter((line) => line.includes('photo-only'))).toEqual([]);
    });
});

/**
 * «Ж-14» (P-239): the HR officer reads the journal of acts with people, on
 * «Люди › Журнал» and on a card's «Журнал» tab, without the panel's door.
 * The answers below are the server's shapes; the routes she is refused
 * («Права» of a card, the plant-wide journal) are recorded and must not be
 * asked.
 */
describe('the HR officer’s journal of acts with people («Ж-14»)', () => {
    const freshPage = () => ({
        status: 'success',
        data: [
            {
                id: 7,
                at: '2026-12-18T10:05:00+02:00',
                kind: 'post',
                actor: 'Кадровичка Ольга',
                worker_id: 1,
                worker_name: 'Бондар Іван',
                worker_archived: false,
                details: 'Посаду змінено: Зварник → Збирач',
            },
            {
                id: 6,
                at: '2026-12-17T09:00:00+02:00',
                kind: 'archive',
                actor: 'Кадровичка Ольга',
                worker_id: null,
                worker_name: null,
                worker_archived: false,
                details: 'Переведено в архів',
            },
        ] as unknown[],
        next: null,
        from: '2026-11-19',
        to: '2026-12-18',
        kinds: ['registration', 'post', 'profile', 'archive', 'payout', 'other'],
    });
    let page: ReturnType<typeof freshPage>;
    const NEVER_HERS = [
        /\/api\/v1\/admin\/roles(\?|$)/,
        /\/api\/v1\/admin\/worker\/\d+\/permissions/,
        /\/api\/v1\/director\/action-logs/,
    ];
    let requested: string[];

    beforeEach(() => {
        requested = [];
        page = freshPage();
        vi.stubGlobal(
            'fetch',
            vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
                const url =
                    typeof input === 'string'
                        ? input
                        : input instanceof URL
                          ? input.href
                          : input.url;
                requested.push(`${init?.method ?? 'GET'} ${url}`);
                const body = url.includes('/api/v1/admin/people-journal')
                    ? page
                    : { status: 'success', data: [] };
                return Promise.resolve(
                    new Response(JSON.stringify(body), {
                        status: 200,
                        headers: { 'Content-Type': 'application/json' },
                    }),
                );
            }),
        );
    });

    const asked = (pattern: RegExp) => requested.filter((line) => pattern.test(line));

    it('opens «Люди › Журнал»: her chips, the lines, and the person behind a line', async () => {
        const user = userEvent.setup();
        withSession(HR_BUNDLE);
        renderList('/panel/people/journal');

        expect(await screen.findByText('Посаду змінено: Зварник → Збирач')).toBeInTheDocument();
        expect(screen.getByRole('tab', { name: 'Журнал' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
        const chips = within(screen.getByRole('group', { name: 'Які дії показати' }))
            .getAllByRole('button')
            .map((chip) => chip.textContent);
        // «Доступи» is manage_accesses', which she does not hold.
        expect(chips).toEqual(['Усі', 'Додано', 'Дані', 'Посада', 'Архів', 'Виплати']);
        expect(screen.getByText('Картку видалено')).toBeInTheDocument();
        expect(asked(/\/api\/v1\/admin\/people-journal\?date_from=/)).toHaveLength(1);

        // The name is the way to the card; she reads the page, not the drawer.
        await user.click(screen.getByRole('button', { name: 'Бондар Іван' }));
        expect(await screen.findByRole('heading', { name: 'Бондар Іван' })).toBeInTheDocument();
        const card = screen.getByRole('tablist', { name: 'Про людину' });
        await user.click(within(card).getByRole('tab', { name: 'Журнал' }));
        await settled();

        expect(asked(/\/api\/v1\/admin\/worker\/1\/journal/)).toHaveLength(1);
        expect(requested.filter((line) => NEVER_HERS.some((p) => p.test(line)))).toEqual([]);
    });

    it('narrows to one kind by its chip and says an empty period with the dates', async () => {
        const user = userEvent.setup();
        withSession(HR_BUNDLE);
        renderList('/panel/people/journal');
        expect(await screen.findByText('Посаду змінено: Зварник → Збирач')).toBeInTheDocument();

        page.data = [];
        await user.click(screen.getByRole('button', { name: 'Посада' }));

        expect(await screen.findByText('За цей період таких записів немає')).toBeInTheDocument();
        expect(asked(/kind=post/)).toHaveLength(1);
        expect(screen.getByText('Період: 19.11.2026 - 18.12.2026.')).toBeInTheDocument();
    });
});
