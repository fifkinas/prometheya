import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { WorkerPayTab } from './WorkerPayTab';
import { authApi } from '@/api/authService';
import type { MyPay } from '@/api/authService';
import type { PayState, WorkerRequest } from '@/api/payments.schema';
import { ToastProvider } from '@/components/ui';
import { enterDay, lendShowPicker, pickerOf } from '@/test/dateField';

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
        getMyAppeals: vi.fn(),
        createRequest: vi.fn(),
        uploadRequestFile: vi.fn(),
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

    it('lets a worker dispute a day that is on no row at all', async () => {
        // «Мене взагалі не внесли» is the commonest reason to dispute, and by
        // definition that day has no row to press. The list can only offer the
        // days somebody was already marked in, so until this button the one
        // complaint the feature exists for could not be filed.
        const user = userEvent.setup();
        vi.mocked(authApi.createRequest).mockResolvedValue(
            request({ id: 14, kind: 'dispute', work_date: '2026-08-27', message: 'Я працював' }),
        );
        renderTab();

        await user.click(await screen.findByText('Оскаржити інший день'));

        const picker = screen.getByLabelText('Який день ви оскаржуєте');
        // Disabled while the day is still nobody's: the server refuses a
        // dispute with no date, and so does the button.
        await user.type(screen.getByLabelText('Що не так із цим днем'), 'Я працював');
        expect(screen.getByText('Надіслати оскарження').closest('button')).toBeDisabled();

        enterDay(picker, '2026-08-27');
        await user.click(screen.getByText('Надіслати оскарження'));

        await waitFor(() =>
            expect(authApi.createRequest).toHaveBeenCalledWith({
                kind: 'dispute',
                work_date: '2026-08-27',
                message: 'Я працював',
            }),
        );
    });

    it('offers no day later than today in Kyiv, and no picker on a row dispute', async () => {
        // The phone's clock is not the plant's: the server refuses anything
        // after the Kyiv date, and a picker that offers one invites the
        // refusal. A dispute opened FROM a row already knows its day.
        const user = userEvent.setup();
        const kyivToday = new Intl.DateTimeFormat('en-CA', {
            timeZone: 'Europe/Kyiv',
            year: 'numeric',
            month: '2-digit',
            day: '2-digit',
        }).format(new Date());
        onTestFinished(lendShowPicker());
        renderTab();

        await user.click(await screen.findByText('Оскаржити інший день'));
        expect(pickerOf(screen.getByLabelText('Який день ви оскаржуєте'))).toHaveAttribute(
            'max',
            kyivToday,
        );

        await user.click(screen.getByRole('button', { name: 'Закрити' }));
        await user.click((await screen.findAllByText('Оскаржити день'))[0]!);

        expect(screen.queryByLabelText('Який день ви оскаржуєте')).not.toBeInTheDocument();
    });

    it('says a dead request list is dead rather than «ви ще нічого не просили»', async () => {
        // Invariant 29. The empty sentence over a failed fetch tells somebody
        // who has asked twice that they never asked at all.
        const user = userEvent.setup();
        vi.mocked(authApi.getMyRequests)
            .mockRejectedValueOnce(new Error('Сервер не відповідає. Перевірте зв’язок.'))
            .mockResolvedValue([request()]);
        renderTab();

        expect(
            await screen.findByText('Сервер не відповідає. Перевірте зв’язок.'),
        ).toBeInTheDocument();
        expect(screen.queryByText(/Ви ще нічого не просили/)).not.toBeInTheDocument();

        await user.click(screen.getByText('Спробувати ще раз'));

        expect(await screen.findByText('Очікує')).toBeInTheDocument();
    });

    it('says the asks are still loading rather than «ви ще нічого не просили»', async () => {
        // The two queries are independent: the tab renders as soon as the pay
        // half answers, so a slow or retrying request list used to sit under a
        // finished screen showing the empty sentence. A person with two open
        // asks read that they had never asked for anything.
        let release!: (rows: never[]) => void;
        vi.mocked(authApi.getMyRequests).mockReturnValue(
            new Promise((resolve) => {
                release = resolve;
            }),
        );
        renderTab();

        expect(await screen.findByText('Завантажуємо ваші запити…')).toBeInTheDocument();
        expect(screen.queryByText(/Ви ще нічого не просили/)).not.toBeInTheDocument();

        release([]);

        expect(await screen.findByText(/Ви ще нічого не просили/)).toBeInTheDocument();
    });

    it('repeats the refusal that hid the whole month, instead of blaming the Wi-Fi', async () => {
        vi.mocked(authApi.getMyPay).mockRejectedValue(new Error('Цей день ще не настав'));
        renderTab();

        expect(await screen.findByText('Цей день ще не настав')).toBeInTheDocument();
        expect(screen.queryByText(/Немає зв'язку із сервером/)).not.toBeInTheDocument();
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

    it('«Інше питання про оплату» writes a pay question in words, read by who holds the right', async () => {
        // «ЗК-2», P-180 D2b: the fourth button, the written kind `pay`.
        const user = userEvent.setup();
        vi.mocked(authApi.getMyAppeals).mockResolvedValue({
            requests: [],
            readers: { pay: ['Бухгалтер', 'Директор'], bug: ['Програміст'], other: ['Директор'] },
        });
        vi.mocked(authApi.createRequest).mockResolvedValue(
            request({ id: 21, kind: 'pay', message: 'Чи буде аванс до 10.12?' }),
        );
        renderTab();

        await user.click(await screen.findByRole('button', { name: 'Інше питання про оплату' }));
        const dialog = await screen.findByRole('dialog');
        expect(
            await within(dialog).findByText('Прочитають: Бухгалтер, Директор.'),
        ).toBeInTheDocument();
        const press = within(dialog).getByRole('button', { name: 'Надіслати питання про оплату' });
        expect(press).toBeDisabled();

        await user.type(
            within(dialog).getByLabelText('Текст звернення'),
            'Чи буде аванс до 10.12?',
        );
        await user.click(press);

        await waitFor(() =>
            expect(authApi.createRequest).toHaveBeenCalledWith({
                kind: 'pay',
                message: 'Чи буде аванс до 10.12?',
                photos: 0,
                videos: 0,
            }),
        );
        expect(
            await within(dialog).findByText(/^Текст надіслано о \d\d:\d\d\.$/),
        ).toBeInTheDocument();
    });

    it('lists the pay asks only: a bug report lives in «Мій профіль»', async () => {
        vi.mocked(authApi.getMyRequests).mockResolvedValue([
            request({ id: 31, kind: 'pay', message: 'Чи буде аванс до 10.12?' }),
            request({ id: 32, kind: 'bug', message: 'Екран не відповідає' }),
        ]);
        renderTab();

        expect(await screen.findByText('Питання про оплату')).toBeInTheDocument();
        expect(screen.queryByText('Помилка в програмі')).toBeNull();
    });
});

/**
 * «БХ-5»: the plant pays cash outside the system, so with no date in
 * «Виплати ведуться з» the cabinet makes no claim about a debt at all; with
 * one it counts the days from it, and a day before it carries no badge.
 */
describe('WorkerPayTab and the date payouts are recorded from', () => {
    beforeEach(() => {
        vi.mocked(authApi.getMyRequests).mockResolvedValue([]);
    });

    const withStates = (first: PayState, second: PayState): Pick<MyPay, 'days'> => {
        const [a, b] = payload().days;
        return {
            days: [
                { ...a!, paid: first === 'paid', pay_state: first },
                { ...b!, paid: second === 'paid', pay_state: second },
            ],
        };
    };

    it('says nothing about a debt while no date is named', async () => {
        vi.mocked(authApi.getMyPay).mockResolvedValue(
            payload({
                ...withStates('paid', 'untracked'),
                unpaid: [],
                payouts_from: null,
                debt: { days: 0, hours: 0, amount: 0, oldest: null },
            }),
        );
        const { container } = renderTab();

        expect(await screen.findByText('Оплачено')).toBeInTheDocument();
        expect(screen.queryByText('Не оплачено')).toBeNull();
        expect(screen.queryByText('Борг заводу перед вами')).toBeNull();
        expect(screen.queryByText('Усі відпрацьовані дні оплачені')).toBeNull();
        expect(container).not.toHaveTextContent(/борг|не оплачено/i);
    });

    it('counts the owed days from the date and leaves a day before it unmarked', async () => {
        vi.mocked(authApi.getMyPay).mockResolvedValue(
            payload({ ...withStates('untracked', 'owed'), payouts_from: '2026-09-02' }),
        );
        renderTab();

        expect(await screen.findByText('Борг заводу перед вами')).toBeInTheDocument();
        expect(screen.getByText('Не оплачено')).toBeInTheDocument();
        expect(screen.queryByText('Оплачено')).toBeNull();
    });
});
