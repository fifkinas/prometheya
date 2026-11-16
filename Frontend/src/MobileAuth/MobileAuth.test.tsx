import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import MobileAuth from './MobileAuth';
import { useWorkerAuth } from '@/features/auth/hooks/useWorkerAuth.ts';
import { authApi } from '@/api/authService';
import { foremanApi } from '@/api/foreman.api';
import { homeApi } from '@/api/home.api';
import { ToastProvider } from '@/components/ui';

vi.mock('@/api/foreman.api', () => ({
    foremanApi: { checkSession: vi.fn(), requestAuth: vi.fn(), getAuthStatus: vi.fn() },
}));

vi.mock('@/api/authService', () => ({
    authApi: { identify: vi.fn() },
}));

// «СК-45», D9: with no floor session and no scanned code the screen asks
// whether this browser holds a home session. None, unless a test says so.
vi.mock('@/api/home.api', () => ({
    homeApi: { session: vi.fn() },
}));
vi.mock('@/MobileAuth/components/HomeCabinet', () => ({
    HomeCabinet: ({ check }: { check: { full_name: string; expires_at: string } }) => (
        <div>
            home-cabinet-stub {check.full_name} {check.expires_at}
        </div>
    ),
}));

/** What POST /auth/identify answers for the contact the person typed. */
function withIdentify(outcome: 'management' | 'promoted' | 'telegram', over = {}) {
    vi.mocked(authApi.identify).mockResolvedValue({
        status: 'success',
        outcome,
        // Both password doors get one: `management` spends it on the password
        // form, `promoted` on the form where they invent a password.
        login_ticket: outcome === 'telegram' ? null : 'ticket-1',
        telegram_ticket: null,
        role_label: outcome === 'telegram' ? null : 'Бригадир',
        password_reset: false,
        ...over,
    });
}

/** Type a phone number into the one field on the screen and press «Далі». */
async function askAbout(user: ReturnType<typeof userEvent.setup>, digits = '501112233') {
    await user.type(screen.getByLabelText('Номер телефону'), digits);
    await user.click(screen.getByRole('button', { name: 'Далі' }));
}

vi.mock('@/features/auth/hooks/useWorkerAuth.ts', () => ({
    useWorkerAuth: vi.fn(),
}));

vi.mock('@/MobileAuth/hooks/useStats', () => ({
    useStats: () => ({ stats: null, error: null, fetchStats: vi.fn() }),
}));

vi.mock('@/MobileAuth/hooks/useMobilePrint', () => ({
    useMobilePrint: () => ({
        isPrintModalOpen: false,
        printStep: 'role',
        setPrintStep: vi.fn(),
        setPrintRole: vi.fn(),
        printAmount: 1,
        setPrintAmount: vi.fn(),
        printStartFrom: 1,
        setPrintStartFrom: vi.fn(),
        printResultMsg: '',
        executePrint: vi.fn(),
        resetAndClose: vi.fn(),
        setTargetWorkerCode: vi.fn(),
        setIsPrintModalOpen: vi.fn(),
    }),
}));

vi.mock('@/MobileAuth/components/AdminDashboard', () => ({
    AdminDashboard: () => <div>admin-dashboard-stub</div>,
}));

// The cabinet itself is covered by Dashboard.test.tsx. What matters here is
// what MobileAuth hands it, so the stub renders the two actions it is passed:
// «Етикетки для стажерів» travelled INTO the cabinet's «Друк» tab on
// 03.09.2026, and this file is what still proves the permission gate decides
// whether anybody ever sees it.
vi.mock('@/MobileAuth/components/Dashboard', () => ({
    Dashboard: ({
        day,
        traineePrintAction,
        printForOthers,
    }: {
        day: string;
        traineePrintAction?: { label: string; onClick: () => void };
        printForOthers?: { foremanCode: string };
    }) => (
        <div>
            worker-dashboard-stub
            <span>day:{day}</span>
            {printForOthers && <span>prints-for:{printForOthers.foremanCode}</span>}
            {traineePrintAction && (
                <button type="button" onClick={traineePrintAction.onClick}>
                    {traineePrintAction.label}
                </button>
            )}
        </div>
    ),
}));

/** What GET /foreman/check-session answers for whoever is on the phone. */
function withSession(permissions: string[] | null, over: Record<string, unknown> = {}) {
    vi.mocked(foremanApi.checkSession).mockResolvedValue(
        permissions === null
            ? { status: 'error', detail: 'Недостатньо прав' }
            : {
                  status: 'success',
                  worker_id: '042',
                  full_name: 'Тест Людина',
                  role: 'senior',
                  permissions,
                  ...over,
              },
    );
}

function renderWithAuth(
    auth: Partial<ReturnType<typeof useWorkerAuth>>,
    entry: string | { pathname: string; state: unknown } = '/',
) {
    vi.mocked(useWorkerAuth).mockReturnValue({
        status: 'success',
        message: '',
        workerNumber: '042',
        workerName: 'Тест Людина',
        role: 'worker',
        // The default is «a code was scanned»: without one the screen is the
        // instruction below, not the forms.
        hasQrSession: true,
        isSubmitting: false,
        canRetry: false,
        retryCheck: vi.fn(),
        login: vi.fn(),
        ...auth,
    } as unknown as ReturnType<typeof useWorkerAuth>);

    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });

    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <MemoryRouter initialEntries={[entry]}>
                    <Routes>
                        <Route path="/" element={<MobileAuth />} />
                        <Route path="/panel" element={<div>panel-page</div>} />
                    </Routes>
                </MemoryRouter>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

/** The login screen, once the home question has been answered. */
async function renderLogin(
    auth: Partial<ReturnType<typeof useWorkerAuth>>,
    entry: string | { pathname: string; state: unknown } = '/',
) {
    const view = renderWithAuth(auth, entry);
    await screen.findByRole('heading', { name: 'Вхід у систему' });
    return view;
}

function renderWithRole(role: string) {
    return renderWithAuth({ role });
}

/**
 * The landing is the SERVER's answer — `landing` and `admin_view` in
 * check-session — not a rule the phone works out for itself («Л-2d», fix 7i).
 *
 * It used to be worked out here, first from a list of role names, which
 * stranded «Програміст» — a role holding every right there is — in the worker
 * cabinet with no way out (owner, 28.08.2026); then from the permission list
 * plus the literal `role !== 'sub_admin'`, which reads as «a line worker» for
 * the post bundle every foreman and senior on the plant wears. Rank and rights
 * live on the server, so the answer is given where they are.
 */
describe('MobileAuth landing', () => {
    beforeEach(() => {
        withSession(null);
    });

    it('sends to «Панель» whoever the server lands on the control panel', async () => {
        withSession(['access_control_panel', 'view_all_logs'], { landing: 'control_panel' });
        renderWithRole('super_admin');
        expect(await screen.findByText('panel-page')).toBeInTheDocument();
    });

    // The regression this describe exists for.
    it('sends «Програміст» to «Панель» too, though no list names it', async () => {
        withSession(['access_control_panel', 'view_all_logs', 'delete_action_logs'], {
            landing: 'control_panel',
        });
        renderWithRole('programmer');
        expect(await screen.findByText('panel-page')).toBeInTheDocument();
    });

    it('sends hr to «Панель» as well: the HR page is its «Штат»', async () => {
        withSession(['view_all_logs'], { landing: 'hr' });
        renderWithRole('hr');
        expect(await screen.findByText('panel-page')).toBeInTheDocument();
    });

    // The bug the older half of this file exists for: a management bundle
    // used to fall through to the plain worker dashboard with no way into the
    // foreman panel.
    it('gives «Бригадир» the admin view with the foreman panel button', async () => {
        withSession(['submit_reports', 'print_for_others'], {
            landing: 'cabinet',
            admin_view: true,
        });
        renderWithRole('sub_admin');
        expect(await screen.findByText('admin-dashboard-stub')).toBeInTheDocument();
        expect(screen.getByText('Відкрити панель бригадира')).toBeInTheDocument();
    });

    it('gives the same admin view to a foreman on his post’s own bundle', async () => {
        // What «Л-2c» makes of the plant's one foreman the morning after: the
        // code becomes `post_12`, which no literal and no local rank table
        // names. The server answers the same two flags for it, so the screen
        // is the same screen.
        withSession(['submit_reports', 'print_for_others'], {
            landing: 'cabinet',
            admin_view: true,
            role: 'post_12',
        });
        renderWithRole('post_12');
        expect(await screen.findByText('admin-dashboard-stub')).toBeInTheDocument();
        expect(screen.getByText('Відкрити панель бригадира')).toBeInTheDocument();
    });

    it('keeps a foreman whose panel right was ticked by hand in his cabinet', async () => {
        // Owner decision 26 of 12.09.2026: the control panel stays a personal
        // tick, and a tick must not move a foreman's phone into a desktop
        // screen. The server weighs rank as well as the right, and answers
        // «cabinet» — the phone obeys it and draws the button instead.
        withSession(['submit_reports', 'access_control_panel', 'print_for_others'], {
            landing: 'cabinet',
            admin_view: true,
        });
        renderWithRole('post_12');

        expect(await screen.findByText('admin-dashboard-stub')).toBeInTheDocument();
        expect(screen.queryByText('panel-page')).not.toBeInTheDocument();
    });

    it('reads a missing landing as the cabinet rather than guessing', async () => {
        // An older server against a newer bundle. The cabinet is the screen
        // everybody may open, so it is the safe default; guessing from the
        // rights here is what the fix removed.
        withSession(['access_control_panel', 'view_all_logs']);
        renderWithRole('super_admin');

        expect(await screen.findByText('worker-dashboard-stub')).toBeInTheDocument();
        expect(screen.queryByText('panel-page')).not.toBeInTheDocument();
    });

    it('leaves a session it could not read on the worker dashboard', async () => {
        // check-session answered «Недостатньо прав» (the `withSession(null)`
        // of the `beforeEach`). A phone with no answer must land somewhere
        // honest, not in a panel whose every request the server would refuse.
        renderWithRole('shift_supervisor');
        expect(await screen.findByText('worker-dashboard-stub')).toBeInTheDocument();
        expect(screen.queryByText('Відкрити панель бригадира')).not.toBeInTheDocument();
    });

    it('keeps a plain worker on the worker dashboard', async () => {
        renderWithRole('worker');
        expect(await screen.findByText('worker-dashboard-stub')).toBeInTheDocument();
        expect(screen.queryByText('Відкрити панель бригадира')).not.toBeInTheDocument();
    });

    it('opens on Kyiv today, not on whatever day the handset thinks it is', async () => {
        // The cabinet lives on personal phones, which roam timezones and carry
        // whatever clock their owner set. `GET /stats` now always sends this
        // day, and the server refuses one ahead of Kyiv's outright, so a
        // device running ahead used to open on a blank «Огляд».
        const kyivToday = new Intl.DateTimeFormat('en-CA', {
            timeZone: 'Europe/Kyiv',
            year: 'numeric',
            month: '2-digit',
            day: '2-digit',
        }).format(new Date());
        renderWithRole('worker');

        expect(await screen.findByText(`day:${kyivToday}`)).toBeInTheDocument();
    });

    // A senior signs in like management but works like a worker — no foreman
    // panel, no admin view, just the personal dashboard.
    it('keeps a senior on the worker dashboard', async () => {
        renderWithRole('senior');
        expect(await screen.findByText('worker-dashboard-stub')).toBeInTheDocument();
        expect(screen.queryByText('Відкрити панель бригадира')).not.toBeInTheDocument();
    });

    it('holds the loader, not the wrong screen, until the session answers', () => {
        // The redirect needs check-session's permissions. Painting the worker
        // cabinet while they are on their way and then yanking it away reads
        // as the page «хаотично перезагружается».
        vi.mocked(foremanApi.checkSession).mockReturnValue(new Promise(() => undefined));
        renderWithRole('super_admin');

        // getAll: the loader says its label twice — once visibly, once sr-only.
        expect(screen.getAllByText('Перевіряємо сесію').length).toBeGreaterThan(0);
        expect(screen.queryByText('worker-dashboard-stub')).not.toBeInTheDocument();
    });
});

/**
 * `/cabinet` — the way BACK from a panel. Without the flag a director
 * following «Кабінет працівника» would bounce straight off `/` into the
 * control panel again.
 */
describe('MobileAuth as the worker cabinet', () => {
    it('shows the cabinet to a session the landing would redirect', async () => {
        withSession(['access_control_panel'], { landing: 'control_panel' });
        vi.mocked(useWorkerAuth).mockReturnValue({
            status: 'success',
            message: '',
            workerNumber: '042',
            workerName: 'Тест Людина',
            role: 'super_admin',
            hasQrSession: true,
            isSubmitting: false,
            canRetry: false,
            retryCheck: vi.fn(),
            login: vi.fn(),
        } as unknown as ReturnType<typeof useWorkerAuth>);

        const queryClient = new QueryClient({
            defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
        });
        render(
            <QueryClientProvider client={queryClient}>
                <ToastProvider>
                    <MemoryRouter initialEntries={['/cabinet']}>
                        <Routes>
                            <Route path="/cabinet" element={<MobileAuth cabinet />} />
                            <Route path="/panel" element={<div>panel-page</div>} />
                        </Routes>
                    </MemoryRouter>
                </ToastProvider>
            </QueryClientProvider>,
        );

        expect(await screen.findByText('worker-dashboard-stub')).toBeInTheDocument();
        expect(screen.queryByText('panel-page')).not.toBeInTheDocument();
    });
});

/**
 * «Л-1»: how far this session prints for other people is the server's answer,
 * given once in check-session as `print_for` — a right AND the post's trade,
 * and the client holds only half of that.
 */
describe('«Друк за працівника» in the cabinet', () => {
    it('hands the cabinet a reach when the server says the person has one', async () => {
        withSession(['print_labels', 'print_for_others'], { print_for: 'trade' });
        renderWithRole('post_9001');

        expect(await screen.findByText('prints-for:042')).toBeInTheDocument();
    });

    it('hands it nothing when the server says nobody', async () => {
        withSession(['print_labels'], { print_for: 'nobody' });
        renderWithRole('worker');

        await waitFor(() => expect(foremanApi.checkSession).toHaveBeenCalled());
        expect(screen.queryByText(/prints-for:/)).not.toBeInTheDocument();
    });

    it('reads a missing answer as nobody rather than guessing from the rights', async () => {
        // An older bundle against a newer server, or the other way round.
        withSession(['print_labels', 'print_for_others']);
        renderWithRole('senior');

        await waitFor(() => expect(foremanApi.checkSession).toHaveBeenCalled());
        expect(screen.queryByText(/prints-for:/)).not.toBeInTheDocument();
    });
});

describe('«Етикетки для стажерів» on the phone', () => {
    // The right is data the director edits from «Системні ролі», so the button
    // may not be drawn from the role in the store — that copy of the rule is
    // exactly what once locked the director out of a panel built for them.
    it('appears for whoever the session says holds the right', async () => {
        withSession(['print_labels', 'print_trainee_labels']);
        renderWithRole('senior');

        await waitFor(() => expect(screen.getByText('Етикетки для стажерів')).toBeInTheDocument());
    });

    it('stays hidden for a worker whose session carries no such right', async () => {
        withSession(['print_labels']);
        renderWithRole('worker');

        await waitFor(() => expect(foremanApi.checkSession).toHaveBeenCalled());
        expect(screen.queryByText('Етикетки для стажерів')).not.toBeInTheDocument();
    });

    it('stays hidden when the session cannot be read at all', async () => {
        withSession(null);
        renderWithRole('worker');

        await waitFor(() => expect(foremanApi.checkSession).toHaveBeenCalled());
        expect(screen.queryByText('Етикетки для стажерів')).not.toBeInTheDocument();
    });

    it('opens the form in a dialog', async () => {
        const user = userEvent.setup();
        withSession(['print_trainee_labels']);
        renderWithRole('senior');

        await user.click(await screen.findByText('Етикетки для стажерів'));
        expect(await screen.findByRole('dialog')).toBeInTheDocument();
        expect(screen.getByText('Друкувати для стажера')).toBeInTheDocument();
    });
});

/**
 * One door instead of three (owner's decision, 21.08.2026).
 *
 * The screen used to decide what to draw before the person had said anything:
 * a «Потрібен QR-код» dead end without a scanned code, a phone form with one,
 * and a «Вхід для керівництва» button beside both. Somebody promoted overnight
 * met all three and could act on none. Now there is one field, and the server
 * says which of them this contact is.
 */
describe('MobileAuth login screen', () => {
    beforeEach(() => {
        withSession(null);
        vi.mocked(authApi.identify).mockReset();
        vi.mocked(homeApi.session).mockResolvedValue({ kind: 'none', notice: null });
    });

    it('asks for a contact and nothing else, code or no code', async () => {
        await renderLogin({ status: 'needs_interaction', hasQrSession: false });

        expect(screen.getByLabelText('Номер телефону')).toBeInTheDocument();
        expect(screen.queryByText('Вхід для керівництва')).not.toBeInTheDocument();
        expect(screen.queryByText('Потрібен код з екрана стола')).not.toBeInTheDocument();
    });

    it('says what the browser just did to itself, above the field and not as a refusal', async () => {
        await renderLogin(
            { status: 'needs_interaction', hasQrSession: false },
            { pathname: '/', state: { notice: 'Цей телефон забуто — його сеанси завершено.' } },
        );

        expect(screen.getByRole('status')).toHaveTextContent(
            'Цей телефон забуто — його сеанси завершено.',
        );
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        expect(screen.getByRole('heading', { name: 'Вхід у систему' })).toBeInTheDocument();
    });

    it('with nothing carried there is nothing to say', async () => {
        await renderLogin({ status: 'needs_interaction', hasQrSession: false });

        expect(screen.queryByRole('status')).not.toBeInTheDocument();
    });

    it('opens the password step by itself for a management contact', async () => {
        const user = userEvent.setup();
        withIdentify('management');
        await renderLogin({ status: 'needs_interaction', hasQrSession: false });

        await askAbout(user);

        expect(await screen.findByLabelText('Пароль або PIN-код')).toBeInTheDocument();
        // The payroll number never reaches the browser — a ticket stands in for
        // it, which is the whole reason the contact is a phone number.
        expect(screen.queryByLabelText('Табельний номер')).not.toBeInTheDocument();
    });

    it('lets a promotion finish itself instead of refusing it', async () => {
        const user = userEvent.setup();
        withIdentify('promoted');
        await renderLogin({ status: 'needs_interaction', hasQrSession: false });

        await askAbout(user);

        expect(await screen.findByText('Вас підвищено')).toBeInTheDocument();
        // A form, not a plaque telling them to go and find a director.
        expect(screen.getByLabelText('Новий пароль')).toBeInTheDocument();
        expect(screen.queryByText(/тимчасовий пароль/)).not.toBeInTheDocument();
    });

    it('sends a worker with no code to the table screen, and back', async () => {
        const user = userEvent.setup();
        withIdentify('telegram');
        await renderLogin({ status: 'needs_interaction', hasQrSession: false });

        await askAbout(user);

        expect(await screen.findByText('Потрібен код з екрана стола')).toBeInTheDocument();
        // Where a new hire is added — the plaque that used to sit under the
        // form, now on the one screen it is an answer to.
        expect(screen.getByText(/бригадир додасть вас/)).toBeInTheDocument();

        await user.click(screen.getByText('Назад'));
        expect(screen.getByLabelText('Номер телефону')).toBeInTheDocument();
    });

    it('spends a scanned code through the door that has always checked it', async () => {
        const user = userEvent.setup();
        const login = vi.fn();
        withIdentify('telegram');
        await renderLogin({ status: 'needs_interaction', hasQrSession: true, login });

        await askAbout(user);

        await waitFor(() => expect(login).toHaveBeenCalledWith('+380501112233'));
    });
});

describe('MobileAuth when the check itself fails', () => {
    beforeEach(() => {
        withSession(null);
    });

    // The screen used to blame the QR code for every failure of /auth/check —
    // the one route that cannot fail because of a QR code.
    it('names the connection, not the code, and retries in place', async () => {
        const user = userEvent.setup();
        const retryCheck = vi.fn();
        renderWithAuth({
            status: 'error',
            message: "Немає зв'язку із сервером. Перевірте Wi-Fi і спробуйте ще раз.",
            canRetry: true,
            retryCheck,
        });

        expect(screen.getByText(/Немає зв'язку із сервером/)).toBeInTheDocument();
        expect(screen.queryByText(/QR-код застарів/)).not.toBeInTheDocument();

        await user.click(screen.getByText('Спробувати ще раз'));
        // Not a reload of `/`: that would throw away the scanned `?session=`
        // and cost a fresh trip to the tablet once the network came back.
        expect(retryCheck).toHaveBeenCalled();
    });
});
