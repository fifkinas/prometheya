import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { WorkerPayTab } from './WorkerPayTab';
import { authApi } from '@/api/authService';
import type { MyPay } from '@/api/authService';
import type { WorkerRequest } from '@/api/payments.schema';
import { ToastProvider } from '@/components/ui';

/**
 * «Скільки я заробив, скільки мені винні, і як про це спитати» — on a phone.
 *
 * The whole risk of putting money back on the shop floor (owner, 03.09.2026,
 * reversing 25.08.2026) is a phone that names a different sum from the cash
 * drawer, so every assertion here is about a figure the server sent rather
 * than about anything this component worked out. The other half is invariant
 * 29: a refused ask must be reported as refused, in the server's own words.
 */

vi.mock('@/api/authService', () => ({
    authApi: {
        getMyPay: vi.fn(),
        getMyRequests: vi.fn(),
        createRequest: vi.fn(),
    },
}));

const payload = (over: Partial<MyPay> = {}): MyPay => ({
    worker: { id: 7, full_name: 'Тест Людина', specialization: 'solderer', is_archived: false },
    month: '2026-09',
    days: [
        {
            date: '2026-09-01',
            hours: 8,
            spec_code: 'solderer',
            spec_label: 'Паяльник',
            amount: 1440,
            paid: true,
            payout_id: 3,
            receipt: { hours: 8, amount: 1440 },
        },
        {
            date: '2026-09-02',
            hours: 7.5,
            spec_code: 'solderer',
            spec_label: 'Паяльник',
            amount: 1350,
            paid: false,
            payout_id: null,
            receipt: null,
        },
    ],
    absences: [{ date: '2026-09-03', reason: 'sick' }],
    unpaid: [
        {
            date: '2026-09-02',
            hours: 7.5,
            spec_code: 'solderer',
            spec_label: 'Паяльник',
            amount: 1350,
            paid: false,
            payout_id: null,
            receipt: null,
        },
    ],
    totals: { today: 0, last3: 1350, week: 2790, month: 2790 },
    debt: { days: 1, hours: 7.5, amount: 1350, oldest: '2026-09-02' },
    ...over,
});

const request = (over: Partial<WorkerRequest> = {}): WorkerRequest => ({
    id: 11,
    worker_id: 7,
    worker_name: 'Тест Людина',
    kind: 'payout',
    work_date: null,
    message: null,
    status: 'open',
    created_at: '2026-09-03T10:00:00+03:00',
    resolved_at: null,
    resolved_by_name: null,
    resolution_comment: null,
    ...over,
});

function renderTab() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <WorkerPayTab month="2026-09-01" onMonthChange={vi.fn()} />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

describe('WorkerPayTab', () => {
    beforeEach(() => {
        vi.mocked(authApi.getMyPay).mockResolvedValue(payload());
        vi.mocked(authApi.getMyRequests).mockResolvedValue([]);
        vi.mocked(authApi.createRequest).mockReset();
    });

    it('sums the four windows the header asks about', async () => {
        renderTab();

        // The three short windows slide from the real today, not from the
        // month on screen: paging the calendar back must not change the answer
        // to «скільки я заробив сьогодні».
        expect(await screen.findByText('Сьогодні')).toBeInTheDocument();
        expect(screen.getAllByText(/2\s790/).length).toBeGreaterThan(0);
        expect(screen.getAllByText(/1\s350/).length).toBeGreaterThan(0);
    });

    it('says of each day whether it has been paid, in a word', async () => {
        renderTab();

        expect(await screen.findByText('Оплачено')).toBeInTheDocument();
        expect(screen.getByText('Не оплачено')).toBeInTheDocument();
        // The absence is in the same list, in date order — it is what explains
        // the gap between two days somebody is looking at.
        expect(screen.getByText('Лікарняний')).toBeInTheDocument();
    });

    it('shows the debt with the day it reaches back to', async () => {
        renderTab();

        expect(await screen.findByText('Борг заводу перед вами')).toBeInTheDocument();
        expect(screen.getByText(/з 02\.09\.2026/)).toBeInTheDocument();
    });

    it('sends a payout ask and says what was sent', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.createRequest).mockResolvedValue(request());
        renderTab();

        await user.click(await screen.findByText('Попросити виплату'));

        await waitFor(() => expect(authApi.createRequest).toHaveBeenCalledWith({ kind: 'payout' }));
        expect(await screen.findByText(/надіслано в контору/)).toBeInTheDocument();
    });

    it('repeats the server refusal word for word instead of inventing one', async () => {
        // Invariant 29. The duplicate guard lives in the schema (a partial
        // unique), and its sentence tells the person what to do next — any
        // wording invented on this side would be a second copy of a rule that
        // is not here.
        const user = userEvent.setup();
        vi.mocked(authApi.createRequest).mockRejectedValue(
            new Error('У вас вже є відкритий запит цього типу'),
        );
        renderTab();

        await user.click(await screen.findByText('Попросити підвищення'));

        expect(
            await screen.findByText('У вас вже є відкритий запит цього типу'),
        ).toBeInTheDocument();
    });

    it('refuses to send a dispute with nothing written in it', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click((await screen.findAllByText('Оскаржити день'))[0]!);

        const send = await screen.findByText('Надіслати оскарження');
        expect(send.closest('button')).toBeDisabled();
        expect(authApi.createRequest).not.toHaveBeenCalled();
    });

    it('sends the disputed day together with the words about it', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.createRequest).mockResolvedValue(
            request({ id: 12, kind: 'dispute', work_date: '2026-09-02', message: 'Я був тут' }),
        );
        renderTab();

        await user.click((await screen.findAllByText('Оскаржити день'))[0]!);
        await user.type(screen.getByLabelText('Що не так із цим днем'), 'Я був тут');
        await user.click(screen.getByText('Надіслати оскарження'));

        await waitFor(() =>
            expect(authApi.createRequest).toHaveBeenCalledWith({
                kind: 'dispute',
                work_date: '2026-09-01',
                message: 'Я був тут',
            }),
        );
        // Closed because the server wrote the row, not because the button was
        // pressed (invariant 29).
        await waitFor(() =>
            expect(screen.queryByLabelText('Що не так із цим днем')).not.toBeInTheDocument(),
        );
    });

    it('shows the answer to an ask with the name and the reason on it', async () => {
        vi.mocked(authApi.getMyRequests).mockResolvedValue([
            request({
                id: 13,
                kind: 'raise',
                status: 'declined',
                resolved_at: '2026-09-03T12:00:00+03:00',
                resolved_by_name: 'Директор Тест',
                resolution_comment: 'Перегляд ставок у жовтні',
            }),
        ]);
        renderTab();

        expect(await screen.findByText('Відхилено')).toBeInTheDocument();
        expect(screen.getByText('Перегляд ставок у жовтні')).toBeInTheDocument();
        expect(screen.getByText(/Директор Тест/)).toBeInTheDocument();
    });
});
