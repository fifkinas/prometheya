import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useSearchParams } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { Dashboard } from './Dashboard';
import { authApi, type MyProduction, type MyTable } from '@/api/authService';
import { homeApi } from '@/api/home.api';
import { productionApi } from '@/api/production.api';
import { ApiError, NetworkError } from '@/api/client';
import { authKeys } from '@/api/queryKeys';
import type { WorkerStats } from '@/api/stats.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { enterDay, lendShowPicker, pickerOf, typedDay } from '@/test/dateField';

/**
 * The worker cabinet, after it became three tabs (03.09.2026).
 *
 * Two things are worth holding here and neither is cosmetic. One: the print
 * button — «Друк етикетки», the single thing this screen exists to do — must
 * stay one tap away, which is what the tab strip bought. Two: the day picker sits ABOVE the
 * strip, so switching tabs cannot change or hide which day is on screen; the
 * panels unmount, so the day has to live above them.
 */

// Everything of the cabinet's own is real here; only what would reach the
// network is replaced, because the table tab is drawn from the server's answer
// about the table and from nothing else.
vi.mock('@/api/authService', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/authService')>();
    return {
        ...actual,
        authApi: {
            ...actual.authApi,
            getMyTable: vi.fn(),
            getMyTables: vi.fn(),
            getMyProduction: vi.fn(),
            getProfile: vi.fn(),
            getMyPay: vi.fn(),
        },
    };
});

// «СК-50»: the card about the road home reads the home block's state; off by
// the plant's switch unless a test turns it on.
const HOME_STATE = {
    status: 'success',
    available: false,
    enabled: false,
    set_at: null,
    reason: null,
    sessions: [],
    switch_on: false,
    belt_lifts_at: null,
};
vi.mock('@/api/home.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/home.api')>();
    return { ...actual, homeApi: { ...actual.homeApi, blockState: vi.fn() } };
});
beforeEach(() => {
    vi.mocked(homeApi.blockState).mockResolvedValue(HOME_STATE);
});

// Partial on both sides: `authService` parses its own answers with schemas
// this module exports, so a bare factory here would take the cabinet's whole
// contract away from it.
vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getMyTableBatteries: vi.fn(),
            createMyTableUnits: vi.fn(),
            finishMyTableRun: vi.fn(),
            reprintMyTableUnit: vi.fn(),
            release: vi.fn(),
            // «ДР-2»: the table tab asks for its unfinished run — none here.
            getMyTableRun: vi.fn().mockResolvedValue(null),
        },
    };
});

vi.mock('@/MobileAuth/components/WorkerPayTab', () => ({
    WorkerPayTab: ({ month }: { month: string }) => <div>pay-tab-stub {month}</div>,
}));

vi.mock('@/MobileAuth/components/MyBadge', () => ({
    MyBadge: ({ name, onClose }: { name: string; onClose: () => void }) => (
        <button onClick={onClose}>badge-card-stub {name}</button>
    ),
}));

// «Профіль» is the person card since «Р-27» pass 3; its read is stubbed with
// the holder's own card, as `/people/me/profile` answers it.
vi.mock('@/api/people.api', () => ({
    peopleApi: {
        profile: vi.fn(),
        myProfile: vi.fn(() =>
            Promise.resolve({
                person: {
                    id: 42,
                    full_name: 'Олена Коваль',
                    photo_version: null,
                    tab_no: '042',
                    posts: ['Зварювальник'],
                    table: null,
                    foreman: null,
                    is_self: true,
                },
                badge: { available: false },
                page: false,
                today: null,
                rates: [{ post: 'Зварювальник', grade: 'Стандарт', hourly: 150 }],
                month: { month: '2026-11', shifts: 1, total: 1200 },
                journal: [],
            }),
        ),
    },
}));

vi.mock('@/features/profile/MyProfileModal', () => ({
    default: () => <div>profile-modal-stub</div>,
}));

// The roster behind «Друк за працівника» («Л-1»). A real one, not a stub of
// the section: what this file has to prove is that three taps reach the print
// call with the right four answers.
const roster = vi.hoisted(() => ({
    workers: [
        {
            id: 7,
            unique_code: '031',
            full_name: 'Шевчук Андрій',
            system_role: 'post_12',
            specialization: 'welder',
            is_hidden: false,
            spec_order: 3,
            photo_version: null,
            print_role: 'welder',
        },
    ],
    refetch: vi.fn(),
}));

vi.mock('@/features/foreman/api/foremanQueries', () => ({
    useWorkersQuery: () => ({ data: roster.workers, error: null, refetch: roster.refetch }),
}));

const stats: WorkerStats = {
    today: 12,
    last_active: 9,
    week_avg: 10,
    trends: { vs_last_active: 33, vs_week_avg: 20 },
    work: {
        today: { state: 'present', hours: 8, minutes: 0, absence_reason: null, pieces: 37 },
        month: { days: 12, hours: 98, minutes: 30, pieces: 412 },
    },
};

/** The month on «Оплата»'s card («Р-27» pass 2): what the full page would say, in one line. */
const PAY = {
    worker: { id: 42, full_name: 'Тест Людина', specialization: 'welder', is_archived: false },
    month: '2026-09-01',
    days: [
        {
            date: '2026-09-02',
            hours: 8,
            spec_code: 'welder',
            spec_label: 'Зварник',
            amount: 1200,
            paid: false,
            rate: { amount: 150, label: 'Зварник', source: 'post' },
        },
    ],
    absences: [],
    unpaid: [],
    totals: { today: 0, last3: 1200, week: 1200, month: 9840 },
    debt: { days: 0, hours: 0, amount: 0, oldest: null },
};

beforeEach(() => {
    vi.mocked(authApi.getMyPay).mockResolvedValue(PAY as never);
});

/** What is left in the address bar, so the hand-off can be shown to clean up after itself. */
function QueryProbe() {
    const [params] = useSearchParams();
    return <span data-testid="query">{params.toString()}</span>;
}

function renderCabinet(
    over: Partial<React.ComponentProps<typeof Dashboard>> = {},
    route = '/cabinet',
) {
    const onDayChange = vi.fn();
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const view = render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <MemoryRouter initialEntries={[route]}>
                        <QueryProbe />
                        <Dashboard
                            workerName="Тест Людина"
                            workerNumber="042"
                            workerId={42}
                            stats={stats}
                            statsError={null}
                            onRetryStats={vi.fn()}
                            day="2026-09-03"
                            onDayChange={onDayChange}
                            onPrintClick={vi.fn()}
                            {...over}
                        />
                    </MemoryRouter>
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
    return { ...view, onDayChange, queryClient };
}

describe('Dashboard screens', () => {
    it('opens on «Сьогодні» with the day, the table and the pay as cards', () => {
        renderCabinet();

        expect(screen.getByRole('tab', { name: 'Сьогодні' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
        for (const card of ['Сьогодні', 'Стіл', 'Оплата']) {
            expect(screen.getByRole('region', { name: card })).toBeInTheDocument();
        }
        // The label counters went to «Друк», the shift to «Табель».
        expect(screen.queryByText('Друк етикеток')).not.toBeInTheDocument();
    });

    it('draws four screens in the dock, in the approved order', () => {
        renderCabinet();

        expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
            'Сьогодні',
            'Друк',
            'Табель',
            'Профіль',
        ]);
    });

    it('keeps the print button one tap away on its own screen', async () => {
        const user = userEvent.setup();
        const onPrintClick = vi.fn();
        renderCabinet({ onPrintClick });

        expect(screen.queryByText('Друк етикетки')).not.toBeInTheDocument();

        await user.click(screen.getByRole('tab', { name: 'Друк' }));
        await user.click(screen.getByText('Друк етикетки'));

        expect(onPrintClick).toHaveBeenCalled();
        expect(screen.getByText('Друк етикеток')).toBeInTheDocument();
    });

    it('draws «Етикетки для стажерів» only for a session that was given it', async () => {
        const user = userEvent.setup();
        const onClick = vi.fn();
        const { unmount } = renderCabinet();
        await user.click(screen.getByRole('tab', { name: 'Друк' }));
        expect(screen.queryByText('Етикетки для стажерів')).not.toBeInTheDocument();
        unmount();

        renderCabinet({ traineePrintAction: { label: 'Етикетки для стажерів', onClick } });
        await user.click(screen.getByRole('tab', { name: 'Друк' }));
        await user.click(screen.getByText('Етикетки для стажерів'));

        expect(onClick).toHaveBeenCalled();
    });

    it('says nothing about a debt on its card while no payout date is named («БХ-5»)', async () => {
        vi.mocked(authApi.getMyPay).mockResolvedValue({ ...PAY, payouts_from: null } as never);
        renderCabinet();

        const card = screen.getByRole('region', { name: 'Оплата' });
        expect(await within(card).findByText('1 зміна · 150 ₴/год')).toBeInTheDocument();
        expect(card).not.toHaveTextContent(/борг/i);
    });

    it('sums the month on its card and opens the full page with the month', async () => {
        const user = userEvent.setup();
        renderCabinet();

        const card = screen.getByRole('region', { name: 'Оплата' });
        expect(await within(card).findByText('9 840 ₴')).toBeInTheDocument();
        expect(
            within(card).getByText('1 зміна · 150 ₴/год · боргу перед вами немає'),
        ).toBeInTheDocument();

        await user.click(within(card).getByRole('button'));

        expect(screen.getByRole('dialog', { name: 'Оплата' })).toBeInTheDocument();
        expect(screen.getByText(/pay-tab-stub/)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Назад' }));
        expect(screen.queryByText(/pay-tab-stub/)).not.toBeInTheDocument();
    });

    it('keeps the panel on the first screen and the account on «Профіль»', async () => {
        const user = userEvent.setup();
        const panelClick = vi.fn();
        renderCabinet({ panelAction: { label: 'Панель керування', onClick: panelClick } });

        await user.click(screen.getByText('Панель керування'));
        expect(panelClick).toHaveBeenCalled();
        expect(screen.queryByText('Вийти з акаунта')).not.toBeInTheDocument();

        await user.click(screen.getByRole('tab', { name: 'Профіль' }));
        expect(screen.getByText('Налаштування акаунта')).toBeInTheDocument();
        expect(screen.getByText('Вийти з акаунта')).toBeInTheDocument();
        // The person card, read from `/people/me/profile`: the post and the
        // payroll number on one line, the rates under it.
        expect(await screen.findByText('Зварювальник · табельний № 042')).toBeInTheDocument();
        expect(screen.getByText('Мої ставки')).toBeInTheDocument();

        await user.click(screen.getByText('Налаштування акаунта'));
        expect(screen.getByText('profile-modal-stub')).toBeInTheDocument();
    });
});

/**
 * «Друк за працівника» («Л-1»).
 *
 * Before it, the cabinet's «Друк» tab printed for the holder of the phone and
 * nobody else, so a senior's labels for his own welder were run off the
 * senior's own number — and the two men's output was wrong for the month,
 * which is what pay is counted on.
 */
describe('Dashboard printing for somebody else', () => {
    it('offers nothing of the sort to a cabinet that was handed no reach', async () => {
        const user = userEvent.setup();
        renderCabinet();

        await user.click(screen.getByRole('tab', { name: 'Друк' }));

        expect(screen.queryByText('Друк за працівника')).not.toBeInTheDocument();
        expect(screen.queryByRole('group', { name: 'Працівник' })).not.toBeInTheDocument();
    });

    it('reaches the printer in three taps, with the sticker the post suggests', async () => {
        const user = userEvent.setup();
        const onPrint = vi.fn();
        renderCabinet({
            printForOthers: { foremanCode: '042', assignablePosts: [], isPrinting: false, onPrint },
        });

        // Tap one: the tab. Tap two: the face. Tap three: print.
        await user.click(screen.getByRole('tab', { name: 'Друк' }));
        await user.click(screen.getByRole('button', { name: /Шевчук Андрій/ }));
        await user.click(screen.getByRole('button', { name: 'Друкувати' }));

        expect(onPrint).toHaveBeenCalledWith({
            targetWorkerCode: '031',
            targetName: 'Шевчук Андрій',
            printRole: 'welder',
            amount: 1,
            startFrom: 1,
        });
    });

    it('says whose output the labels land in', async () => {
        const user = userEvent.setup();
        renderCabinet({
            printForOthers: {
                foremanCode: '042',
                assignablePosts: [],
                isPrinting: false,
                onPrint: vi.fn(),
            },
        });

        await user.click(screen.getByRole('tab', { name: 'Друк' }));

        expect(
            screen.getByText('Етикетки підуть на його номер і в його виробіток, не у ваш.'),
        ).toBeInTheDocument();
    });

    it('asks for a person instead of printing for nobody', async () => {
        const user = userEvent.setup();
        const onPrint = vi.fn();
        renderCabinet({
            printForOthers: { foremanCode: '042', assignablePosts: [], isPrinting: false, onPrint },
        });

        await user.click(screen.getByRole('tab', { name: 'Друк' }));
        await user.click(screen.getByRole('button', { name: 'Друкувати' }));

        expect(onPrint).not.toHaveBeenCalled();
        expect(screen.getByRole('alert')).toHaveTextContent('Оберіть працівника');
    });

    it('keeps its own button out of reach while a run is on its way', async () => {
        const user = userEvent.setup();
        renderCabinet({
            printForOthers: {
                foremanCode: '042',
                assignablePosts: [],
                isPrinting: true,
                onPrint: vi.fn(),
            },
        });

        await user.click(screen.getByRole('tab', { name: 'Друк' }));

        // Paper is irreversible, and the plant numbers its labels.
        expect(screen.getByRole('button', { name: 'Друкуємо…' })).toBeDisabled();
    });
});

describe('Dashboard day picker', () => {
    /** The picker lives on «Табель» since «Р-27» pass 2: «Сьогодні» is always today. */
    async function openDays() {
        await userEvent.setup().click(screen.getByRole('tab', { name: 'Табель' }));
    }

    it('reports the picked day upwards, where the stats query is keyed by it', async () => {
        // The refetch is the query key's doing — the day is part of
        // statsKeys.worker — so what this component owes is the report.
        const { onDayChange } = renderCabinet();
        await openDays();

        // The whole «дд.мм.рррр» at once, as a paste or the last digit typed:
        // the field reports the day on the spot, as the native field did.
        enterDay(screen.getByLabelText(/Дані за день/), '2026-08-12');

        await waitFor(() => expect(onDayChange).toHaveBeenCalledWith('2026-08-12'));
    });

    it('offers no day that has not happened yet', async () => {
        onTestFinished(lendShowPicker());
        renderCabinet();
        await openDays();

        expect(pickerOf(screen.getByLabelText(/Дані за день/))).toHaveAttribute('max');
    });

    it('keeps the day when the screens are switched', async () => {
        const user = userEvent.setup();
        renderCabinet({ day: '2026-08-12' });

        for (const tab of ['Друк', 'Сьогодні', 'Табель']) {
            await user.click(screen.getByRole('tab', { name: tab }));
        }
        expect(screen.getByLabelText(/Дані за день/)).toHaveValue(typedDay('2026-08-12'));
    });

    it('names the day the counters are about instead of calling it today', async () => {
        const user = userEvent.setup();
        renderCabinet({ day: '2026-08-12' });

        await user.click(screen.getByRole('tab', { name: 'Друк' }));
        expect(screen.getByText('Етикеток за 12.08.2026')).toBeInTheDocument();
        await user.click(screen.getByRole('tab', { name: 'Табель' }));
        expect(screen.getByText('Зміна 12.08.2026')).toBeInTheDocument();
    });

    it('caps the picker at today in Kyiv, not at the day the handset believes', async () => {
        const kyivToday = new Intl.DateTimeFormat('en-CA', {
            timeZone: 'Europe/Kyiv',
            year: 'numeric',
            month: '2-digit',
            day: '2-digit',
        }).format(new Date());
        onTestFinished(lendShowPicker());
        renderCabinet();
        await openDays();

        expect(pickerOf(screen.getByLabelText(/Дані за день/))).toHaveAttribute('max', kyivToday);
    });
});

/**
 * Invariant 29: a refused read is not an empty day. Both used to reach this
 * screen as `stats === null` and were drawn as the same blank «Огляд».
 */
describe('Dashboard: the road home on the first screen («СК-50»)', () => {
    it('stands on «Сьогодні» and a step opens «Мій профіль»', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getProfile).mockResolvedValue({
            full_name: 'Тест Людина',
            unique_code: '042',
            specialization: null,
            phone: null,
            email: null,
            editable: [],
            telegram_bound: false,
        });
        vi.mocked(homeApi.blockState).mockResolvedValue({ ...HOME_STATE, switch_on: true });
        renderCabinet();

        const step = await screen.findByRole('button', { name: /Підключити Telegram/ });
        expect(
            screen.getByRole('heading', { name: 'Зарплата й виробіток з дому - два кроки' }),
        ).toBeInTheDocument();
        await user.click(step);

        expect(screen.getByText('profile-modal-stub')).toBeInTheDocument();
    });
});

describe('Dashboard when the chat went with a phone («СК-35»)', () => {
    const PROFILE = {
        full_name: 'Тест Людина',
        unique_code: '042',
        specialization: null,
        phone: null,
        email: null,
        editable: [],
    };
    const LINE = "Telegram відв'язано разом із телефоном - підключіть знову";

    it('says so on the first screen, and the way to repair it opens «Мій профіль»', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getProfile).mockResolvedValue({
            ...PROFILE,
            telegram_lost_with_phone: true,
        });
        renderCabinet();

        expect(await screen.findByText(LINE)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Відкрити «Мій профіль»' }));

        expect(screen.getByText('profile-modal-stub')).toBeInTheDocument();
    });

    it('says nothing otherwise', async () => {
        vi.mocked(authApi.getProfile).mockResolvedValue({
            ...PROFILE,
            telegram_lost_with_phone: false,
        });
        renderCabinet();

        await waitFor(() => expect(authApi.getProfile).toHaveBeenCalled());
        expect(screen.queryByText(LINE)).toBeNull();
    });
});

describe('Dashboard «Мій бейдж»', () => {
    const PROFILE = {
        full_name: 'Тест Людина',
        unique_code: '042',
        specialization: null,
        phone: null,
        email: null,
        editable: [],
    };
    const BUTTON = { name: 'Мій бейдж' };

    afterEach(() => {
        vi.mocked(authApi.getProfile).mockReset();
    });

    it('offers it on the first screen and opens the card in one tap', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getProfile).mockResolvedValue({ ...PROFILE, phone_badge: true });
        renderCabinet();

        await user.click(await screen.findByRole('button', BUTTON));

        expect(screen.getByText('badge-card-stub Тест Людина')).toBeInTheDocument();
    });

    it('offers nothing to an account the server says has no badge on the phone', async () => {
        vi.mocked(authApi.getProfile).mockResolvedValue({ ...PROFILE, phone_badge: false });
        renderCabinet();

        await waitFor(() => expect(authApi.getProfile).toHaveBeenCalled());
        await waitFor(() => expect(screen.getByText('Тест Людина')).toBeInTheDocument());
        expect(screen.queryByRole('button', BUTTON)).toBeNull();
    });

    it('offers nothing to a table session, whose profile read is refused', async () => {
        vi.mocked(authApi.getProfile).mockRejectedValue(
            new ApiError(403, { detail: 'Цей вхід за столом.' }),
        );
        renderCabinet();

        await waitFor(() => expect(authApi.getProfile).toHaveBeenCalled());
        await act(async () => {});
        expect(screen.queryByRole('button', BUTTON)).toBeNull();
    });

    it('still offers it when the read never reached the server: the card says what to do', async () => {
        vi.mocked(authApi.getProfile).mockRejectedValue(new NetworkError('немає'));
        renderCabinet();

        expect(await screen.findByRole('button', BUTTON)).toBeInTheDocument();
    });

    it('stands once on the first screen, beside the name', async () => {
        vi.mocked(authApi.getProfile).mockResolvedValue({ ...PROFILE, phone_badge: true });
        renderCabinet();

        expect(await screen.findAllByRole('button', BUTTON)).toHaveLength(1);
    });
});

describe('Dashboard when the counters could not be read', () => {
    it('repeats the server refusal and offers the way to ask again', async () => {
        const user = userEvent.setup();
        const onRetryStats = vi.fn();
        renderCabinet({
            stats: null,
            statsError: new Error('Цей день ще не настав'),
            onRetryStats,
        });
        await user.click(screen.getByRole('tab', { name: 'Табель' }));

        expect(screen.getByText('Цей день ще не настав')).toBeInTheDocument();

        await user.click(screen.getByText('Спробувати ще раз'));
        expect(onRetryStats).toHaveBeenCalled();
    });

    it('draws no error over a day that simply has nothing on it', () => {
        renderCabinet({ stats: null });

        expect(screen.queryByText('Спробувати ще раз')).not.toBeInTheDocument();
        expect(screen.queryByText('Дані за цей день не показані')).not.toBeInTheDocument();
    });
});

/**
 * The tab that exists only while the person is standing at a table («М-5»).
 *
 * It is the first tab in this cabinet decided by the server rather than by the
 * build, so three things have to hold. It appears and disappears with the
 * binding — a selected tab whose panel has gone draws a blank screen under a
 * live thumb. The bind screen's hand-off opens it once and then lets go of the
 * address bar, or a reload days later drags the person back onto a table they
 * left. And the cabinet opens no websocket: `station:<code>` asks for the
 * kiosk cookie, which no phone carries, so a subscription here would knock on
 * `/ws` every three seconds for as long as the screen is open and be refused
 * every time.
 */
describe('Dashboard while a table is held', () => {
    const TABLE: MyTable = {
        binding: {
            workplace: {
                id: 1,
                code: '1_2',
                station_kind: 'assembly',
                label_uk: 'Складання 1',
                is_active: true,
                first_on_at: null,
                can_delete: false,
                allowed_posts: null,
            },
            allowed_posts_labels: [],
            bound_at: '2026-09-17T07:12:00+03:00',
            moved_from: null,
        },
        printer: {
            label_uk: 'Принтер столу «Складання 1»',
            own: true,
            state: 'ok',
            detail: null,
            last_seen_at: '2026-09-17T09:59:40+03:00',
        },
        current_battery: {
            id: 5,
            name: 'PRO-6S3P-21700-EVE50E-01',
            display_name: null,
            norm: 12,
            norm_weld: null,
        },
        orders_only: false,
    };

    const FREE: MyTable = {
        binding: null,
        printer: null,
        current_battery: null,
        orders_only: false,
    };
    // Seated, the tab is named by the table («У-0b»).
    const SEATED = 'Стіл · Складання 1';

    const DAY: MyProduction = {
        date: '2026-09-03',
        counts: {
            printed: 0,
            assembled: 0,
            welded: 0,
            soldered: 0,
            tested_ok: 0,
            tested_defect: 0,
        },
        printed_by_battery: [],
        labels: {
            printed: 0,
            scanned: 0,
            discarded: 0,
            erased: 0,
            unused: 0,
            unused_serials: [],
        },
        events: [],
        norm: { percent: null, without_norm: 0, source: 'scans', tasks: [] },
    };

    let sockets: string[];

    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(authApi.getMyTable).mockResolvedValue(FREE);
        vi.mocked(authApi.getMyProduction).mockResolvedValue(DAY);
        vi.mocked(productionApi.getMyTableBatteries).mockResolvedValue([]);
        vi.mocked(productionApi.release).mockResolvedValue(undefined as never);
        sockets = [];
        vi.stubGlobal(
            'WebSocket',
            class {
                constructor(url: string) {
                    sockets.push(url);
                }
                close() {}
                addEventListener() {}
                removeEventListener() {}
            },
        );
    });

    const tableCard = () => screen.getByRole('region', { name: 'Стіл' });

    it('says «Ви зараз не за столом» on the card for a person at no table («П-10»)', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyTables).mockResolvedValue({
            tables: [],
            plan: null,
            home_letter: null,
        });
        renderCabinet();

        expect(
            await within(tableCard()).findByRole('heading', { name: 'Ви зараз не за столом' }),
        ).toBeInTheDocument();
        await user.click(within(tableCard()).getByRole('button', { name: 'Взяти стіл' }));
        expect(screen.getByRole('dialog', { name: 'Взяти стіл' })).toBeInTheDocument();
    });

    it('names the held table one step above the card and offers the two moves', async () => {
        vi.mocked(authApi.getMyTable).mockResolvedValue(TABLE);
        renderCabinet();

        expect(await within(tableCard()).findByText('Складання 1')).toBeInTheDocument();
        expect(within(tableCard()).getByRole('button', { name: 'Пересісти' })).toBeInTheDocument();
        expect(
            within(tableCard()).getByRole('button', { name: 'Звільнити стіл' }),
        ).toBeInTheDocument();
        // Today's instructions, named by the article on the table.
        expect(
            within(tableCard()).getByRole('button', {
                name: 'Інструкція PRO-6S3P-21700-EVE50E-01',
            }),
        ).toBeInTheDocument();
    });

    it('opens the table page when the bind screen hands the person over, and lets the address go', async () => {
        vi.mocked(authApi.getMyTable).mockResolvedValue(TABLE);
        renderCabinet({}, '/cabinet?from=table');

        expect(await screen.findByRole('dialog', { name: SEATED })).toBeInTheDocument();
        // The parameter did its one job. Left in place, a reload or the back
        // button a week later would open the table for somebody nowhere near it.
        await waitFor(() => expect(screen.getByTestId('query')).toHaveTextContent(''));
    });

    it('opens on «Сьогодні» for a seated person, the table one tap away on its card', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyTable).mockResolvedValue(TABLE);
        renderCabinet();

        await within(tableCard()).findByText('Складання 1');
        expect(screen.getByRole('tab', { name: 'Сьогодні' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
        await user.click(within(tableCard()).getByText('Складання 1'));
        expect(screen.getByRole('dialog', { name: SEATED })).toBeInTheDocument();
    });

    it('keeps the screen the person chose when the table is polled again', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyTable).mockResolvedValue(TABLE);
        const { queryClient } = renderCabinet();

        await within(tableCard()).findByText('Складання 1');
        await user.click(screen.getByRole('tab', { name: 'Друк' }));
        await act(() => queryClient.invalidateQueries({ queryKey: authKeys.myTable() }));

        expect(screen.getByRole('tab', { name: 'Друк' })).toHaveAttribute('aria-selected', 'true');
    });

    it('lets the table go from the card, and the card offers a table again', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyTable).mockResolvedValue(TABLE);
        renderCabinet();

        await within(tableCard()).findByText('Складання 1');
        vi.mocked(authApi.getMyTable).mockResolvedValue(FREE);
        await user.click(within(tableCard()).getByRole('button', { name: 'Звільнити стіл' }));

        expect(productionApi.release).toHaveBeenCalled();
        expect(
            await within(tableCard()).findByRole('heading', { name: 'Ви зараз не за столом' }),
        ).toBeInTheDocument();
    });

    it('opens the doors to another table from «Пересісти», naming the table being left', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyTable).mockResolvedValue(TABLE);
        vi.mocked(authApi.getMyTables).mockResolvedValue({
            tables: [],
            plan: null,
            home_letter: null,
        });
        renderCabinet();

        await user.click(await within(tableCard()).findByRole('button', { name: 'Пересісти' }));

        expect(screen.getByRole('dialog', { name: 'Пересісти' })).toBeInTheDocument();
        expect(
            await screen.findByRole('heading', { name: 'Пересісти зі столу Складання 1' }),
        ).toBeInTheDocument();
    });

    it('shows the doors on the open table page when somebody takes the table at the wall', async () => {
        vi.mocked(authApi.getMyTable).mockResolvedValue(TABLE);
        vi.mocked(authApi.getMyTables).mockResolvedValue({
            tables: [],
            plan: null,
            home_letter: null,
        });
        const { queryClient } = renderCabinet({}, '/cabinet?from=table');

        const page = await screen.findByRole('dialog', { name: SEATED });
        await within(page).findByRole('button', { name: 'Звільнити стіл' });
        vi.mocked(authApi.getMyTable).mockResolvedValue(FREE);
        await act(() => queryClient.invalidateQueries({ queryKey: authKeys.myTable() }));

        const doors = await screen.findByRole('dialog', { name: 'Стіл' });
        expect(
            await within(doors).findByRole('heading', { name: 'Ви зараз не за столом' }),
        ).toBeInTheDocument();
    });

    it('never opens a websocket, on any screen', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyTable).mockResolvedValue(TABLE);
        renderCabinet();

        await within(tableCard()).findByText('Складання 1');
        for (const name of ['Друк', 'Табель', 'Профіль', 'Сьогодні']) {
            await user.click(screen.getByRole('tab', { name }));
        }

        expect(sockets).toEqual([]);
    });
});
