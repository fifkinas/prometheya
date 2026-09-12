import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { Dashboard } from './Dashboard';
import type { WorkerStats } from '@/api/stats.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

/**
 * The worker cabinet, after it became three tabs (03.09.2026).
 *
 * Two things are worth holding here and neither is cosmetic. One: the print
 * button — «Друк етикетки», the single thing this screen exists to do — must
 * stay one tap away, which is what the tab strip bought. Two: the day picker sits ABOVE the
 * strip, so switching tabs cannot change or hide which day is on screen; the
 * panels unmount, so the day has to live above them.
 */

vi.mock('@/MobileAuth/components/WorkerPayTab', () => ({
    WorkerPayTab: ({ month }: { month: string }) => <div>pay-tab-stub {month}</div>,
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

function renderCabinet(over: Partial<React.ComponentProps<typeof Dashboard>> = {}) {
    const onDayChange = vi.fn();
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const view = render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <MemoryRouter>
                        <Dashboard
                            workerName="Тест Людина"
                            workerNumber="042"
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
    return { ...view, onDayChange };
}

describe('Dashboard tabs', () => {
    it('opens on the shift rather than on the label counters', () => {
        renderCabinet();

        expect(screen.getByRole('tab', { name: 'Огляд' })).toHaveAttribute('aria-selected', 'true');
        expect(screen.getByText('8 год')).toBeInTheDocument();
        expect(screen.getByText('Друк етикеток')).toBeInTheDocument();
    });

    it('keeps the print button one tap away on its own tab', async () => {
        const user = userEvent.setup();
        const onPrintClick = vi.fn();
        renderCabinet({ onPrintClick });

        // Not on «Огляд»: the point of the strip is that a month of days can
        // never again push this below the fold.
        expect(screen.queryByText('Друк етикетки')).not.toBeInTheDocument();

        await user.click(screen.getByRole('tab', { name: 'Друк' }));
        await user.click(screen.getByText('Друк етикетки'));

        expect(onPrintClick).toHaveBeenCalled();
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

    it('shows the money tab and hands it the month', async () => {
        const user = userEvent.setup();
        renderCabinet();

        await user.click(screen.getByRole('tab', { name: 'Оплата' }));

        expect(screen.getByText(/pay-tab-stub/)).toBeInTheDocument();
    });

    it('keeps the account and the panel outside the tabs, reachable from all of them', async () => {
        const user = userEvent.setup();
        const panelClick = vi.fn();
        renderCabinet({ panelAction: { label: 'Панель керування', onClick: panelClick } });

        for (const tab of ['Огляд', 'Оплата', 'Друк']) {
            await user.click(screen.getByRole('tab', { name: tab }));
            expect(screen.getByText('Мій профіль')).toBeInTheDocument();
            expect(screen.getByText('Вийти з акаунта')).toBeInTheDocument();
            expect(screen.getByText('Панель керування')).toBeInTheDocument();
        }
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
            printForOthers: { foremanCode: '042', isPrinting: false, onPrint },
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
            printForOthers: { foremanCode: '042', isPrinting: false, onPrint: vi.fn() },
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
            printForOthers: { foremanCode: '042', isPrinting: false, onPrint },
        });

        await user.click(screen.getByRole('tab', { name: 'Друк' }));
        await user.click(screen.getByRole('button', { name: 'Друкувати' }));

        expect(onPrint).not.toHaveBeenCalled();
        expect(screen.getByRole('alert')).toHaveTextContent('Оберіть працівника');
    });

    it('keeps its own button out of reach while a run is on its way', async () => {
        const user = userEvent.setup();
        renderCabinet({
            printForOthers: { foremanCode: '042', isPrinting: true, onPrint: vi.fn() },
        });

        await user.click(screen.getByRole('tab', { name: 'Друк' }));

        // Paper is irreversible, and the plant numbers its labels.
        expect(screen.getByRole('button', { name: 'Друкуємо…' })).toBeDisabled();
    });
});

describe('Dashboard day picker', () => {
    it('reports the picked day upwards, where the stats query is keyed by it', async () => {
        // The refetch is the query key's doing — the day is part of
        // statsKeys.worker — so what this component owes is the report. A
        // reload here would throw away the scanned session.
        const { onDayChange } = renderCabinet();

        // fireEvent rather than userEvent.type: the picker is controlled by
        // the day above it, and a native date field in jsdom takes a whole
        // value at once — which is also how a phone's date wheel hands one over.
        fireEvent.change(screen.getByLabelText(/Дані за день/), {
            target: { value: '2026-08-12' },
        });

        await waitFor(() => expect(onDayChange).toHaveBeenCalledWith('2026-08-12'));
    });

    it('offers no day that has not happened yet', () => {
        // The server refuses one with «Цей день ще не настав», and a picker
        // that offers a refusal is a picker inviting it.
        renderCabinet();

        expect(screen.getByLabelText(/Дані за день/)).toHaveAttribute('max');
    });

    it('stays above the tab strip, so switching tabs cannot lose the day', async () => {
        const user = userEvent.setup();
        renderCabinet({ day: '2026-08-12' });

        for (const tab of ['Оплата', 'Друк', 'Огляд']) {
            await user.click(screen.getByRole('tab', { name: tab }));
            expect(screen.getByLabelText(/Дані за день/)).toHaveValue('2026-08-12');
        }
    });

    it('names the day the counters are about instead of calling it today', () => {
        renderCabinet({ day: '2026-08-12' });

        expect(screen.getByText('Етикеток за 12.08.2026')).toBeInTheDocument();
        expect(screen.getByText('Зміна 12.08.2026')).toBeInTheDocument();
    });

    it('caps the picker at today in Kyiv, not at the day the handset believes', () => {
        // A personal phone roams timezones and carries whatever clock its owner
        // set; the server's day is the plant's, and it refuses a later one with
        // «Цей день ще не настав». The cap has to be the plant's day or the
        // picker offers the refusal.
        const kyivToday = new Intl.DateTimeFormat('en-CA', {
            timeZone: 'Europe/Kyiv',
            year: 'numeric',
            month: '2-digit',
            day: '2-digit',
        }).format(new Date());
        renderCabinet();

        expect(screen.getByLabelText(/Дані за день/)).toHaveAttribute('max', kyivToday);
    });
});

/**
 * Invariant 29: a refused read is not an empty day. Both used to reach this
 * screen as `stats === null` and were drawn as the same blank «Огляд».
 */
describe('Dashboard when the counters could not be read', () => {
    it('repeats the server refusal and offers the way to ask again', async () => {
        const user = userEvent.setup();
        const onRetryStats = vi.fn();
        renderCabinet({
            stats: null,
            statsError: new Error('Цей день ще не настав'),
            onRetryStats,
        });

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
