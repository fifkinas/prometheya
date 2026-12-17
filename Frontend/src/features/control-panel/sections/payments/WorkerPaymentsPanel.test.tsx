import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import WorkerPaymentsPanel from './WorkerPaymentsPanel';
import { directorApi, type WorkerPayments } from '@/api/director.api';
import { staffApi, type WorkerPayRate } from '@/api/staff.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { enterDay } from '@/test/dateField';

// The schemas and `dayExportedFrom` stay real: the day modal reads a refusal
// through them («Х-9»).
vi.mock('@/api/director.api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/director.api')>()),
    directorApi: {
        getWorkerPayments: vi.fn(),
        payWorkerDays: vi.fn(),
        overrideDayAttendance: vi.fn(),
        voidPayout: vi.fn(),
    },
}));

vi.mock('@/api/staff.api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/staff.api')>()),
    staffApi: {
        getWorkerPayRate: vi.fn(),
        setWorkerPayRate: vi.fn(),
        withdrawWorkerPayRate: vi.fn(),
    },
}));

const HIGH = { amount: 180, label: 'Висока', source: 'post' };

/** «Ставка» on top of the panel: the post's rate, no personal one yet. */
const payRate = (over: Partial<WorkerPayRate> = {}): WorkerPayRate => ({
    worker_id: 7,
    now: HIGH,
    post: HIGH,
    personal: null,
    next: null,
    history: [],
    ...over,
});

const PAID = {
    status: 'success',
    payout_id: 3,
    days: 1,
    total_amount: 1440,
    period: '04.08.2026',
    rates: 'ставки: Висока 180 ₴/год × 8 год',
};

const day = (date: string, over: Partial<WorkerPayments['days'][number]> = {}) => ({
    date,
    hours: 8,
    spec_code: 'welder',
    spec_label: 'Зварник',
    amount: 1440,
    rate: HIGH,
    paid: false,
    payout_id: null,
    receipt: null,
    ...over,
});

const payload = (over: Partial<WorkerPayments> = {}): WorkerPayments => ({
    worker: {
        id: 7,
        full_name: 'Іваненко Іван Іванович',
        specialization: 'welder',
        is_archived: false,
    },
    month: '2026-08-01',
    rate_now: HIGH,
    days: [day('2026-08-03', { paid: true }), day('2026-08-04')],
    absences: [],
    unpaid: [day('2026-08-04')],
    debt: { days: 1, hours: 8, amount: 1440, oldest: '2026-08-04', by_rate: [] },
    ...over,
});

function renderPanel(canPay = true, canOverride = false, canManageRates = true) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(
        <WorkerPaymentsPanel
            workerId={7}
            canPay={canPay}
            canOverride={canOverride}
            canManageRates={canManageRates}
        />,
        { wrapper },
    );
}

/** Two owed days, so a partial selection has something to leave out. */
const twoOwed = () =>
    payload({
        days: [day('2026-08-03'), day('2026-08-04')],
        unpaid: [day('2026-08-03'), day('2026-08-04')],
        debt: { days: 2, hours: 16, amount: 2880, oldest: '2026-08-03', by_rate: [] },
    });

/** «Щ-7» D1: a press on an owed day of the calendar picks it. */
const pick = async (date: string) =>
    userEvent.click(await screen.findByRole('button', { name: `Обрати день ${date} до оплати` }));

/** The bar's button once days are picked — «Оплатити 2 дн. · 2 880 ₴». */
const payBar = (days: number) =>
    screen.getByRole('button', { name: new RegExp(`^Оплатити ${days} дн\\. · `) });

/** «Розрахувати зараз»: the lines, «Разом» and «Інша сума для цих днів». */
const openTally = async () =>
    userEvent.click(await screen.findByRole('button', { name: 'Розрахувати зараз' }));

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(payload());
    vi.mocked(staffApi.getWorkerPayRate).mockResolvedValue(payRate());
});

describe('WorkerPaymentsPanel', () => {
    // «M2-21a»: on the reader's own card the server would refuse each of these.
    it('draws nothing that pays on a card the server says is locked to its reader', async () => {
        const base = payload();
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({ worker: { ...base.worker, own_hours_locked: true } }),
        );
        renderPanel(true, true);

        expect(
            await screen.findByText('Власні години та оплату править керівник.'),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /^Оплатити/ })).toBeNull();
        expect(screen.queryByText('Оберіть дні в календарі або нижче')).toBeNull();
    });

    it('says nothing of the kind on anybody else’s card', async () => {
        renderPanel(true, true);

        expect(await screen.findByRole('button', { name: 'Оплатити' })).toBeInTheDocument();
        expect(screen.queryByText('Власні години та оплату править керівник.')).toBeNull();
    });

    it('names the debt in days, hours and money', async () => {
        renderPanel();

        expect(await screen.findByText(/Не оплачено/)).toBeInTheDocument();
        expect(screen.getAllByText(/1 440 ₴/).length).toBeGreaterThan(0);
    });

    it('says so plainly when everything is settled, and offers nothing to press', async () => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({
                unpaid: [],
                debt: { days: 0, hours: 0, amount: 0, oldest: null, by_rate: [] },
            }),
        );
        renderPanel();

        expect(await screen.findByText('Усі відпрацьовані дні оплачені')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /^Оплатити/ })).not.toBeInTheDocument();
    });

    it('lists the unpaid days one by one under the calendar', async () => {
        renderPanel();

        expect(
            await screen.findByText(/04\.08 · Зварник · 8 год × 180\s₴\/год \(Висока\)/),
        ).toBeInTheDocument();
    });

    it('sends the dates and nothing typed: each day at the rate of its day («Щ»)', async () => {
        vi.mocked(directorApi.payWorkerDays).mockResolvedValue(PAID);
        renderPanel();

        await pick('04.08.2026');
        await userEvent.click(payBar(1));
        await userEvent.click(await screen.findByRole('button', { name: 'Оплатити' }));

        await waitFor(() =>
            expect(directorApi.payWorkerDays).toHaveBeenCalledWith(7, ['2026-08-04'], {}),
        );
        expect(await screen.findByText(/ставки: Висока 180/)).toBeInTheDocument();
    });

    it('offers no rate fields, only the one-off amount', async () => {
        renderPanel();

        await openTally();
        expect(screen.queryByLabelText('Висока ставка')).not.toBeInTheDocument();
        expect(screen.getByLabelText(/Інша сума для цих днів/)).toBeInTheDocument();
    });

    it('pays every selected day at the one-off amount and previews it', async () => {
        vi.mocked(directorApi.payWorkerDays).mockResolvedValue(PAID);
        renderPanel();

        await pick('04.08.2026');
        await openTally();
        await userEvent.type(screen.getByLabelText(/Інша сума для цих днів/), '200');
        expect(screen.getByText(/Попередньо: 8 год × 200/)).toHaveTextContent('1 600');
        await userEvent.click(payBar(1));
        await userEvent.click(await screen.findByRole('button', { name: 'Оплатити' }));

        await waitFor(() =>
            expect(directorApi.payWorkerDays).toHaveBeenCalledWith(7, ['2026-08-04'], {
                rateOverride: 200,
            }),
        );
    });

    it('draws the one-off amount disabled for the accountant and pays at the list rates («БХ-2a»)', async () => {
        vi.mocked(directorApi.payWorkerDays).mockResolvedValue(PAID);
        renderPanel(true, false, false);

        await pick('04.08.2026');
        await openTally();
        const field = screen.getByLabelText(/Інша сума для цих днів/);
        expect(field).toBeDisabled();
        expect(field).toHaveAccessibleDescription(
            'Змінювати ставки може той, хто має право «Ставки та правила оплати»',
        );
        await userEvent.click(payBar(1));
        await userEvent.click(await screen.findByRole('button', { name: 'Оплатити' }));

        await waitFor(() =>
            expect(directorApi.payWorkerDays).toHaveBeenCalledWith(7, ['2026-08-04'], {}),
        );
    });

    it('leaves the field empty: each day at its own rate, the button open', async () => {
        renderPanel();

        await pick('04.08.2026');
        await openTally();
        expect(screen.getByText('Порожньо — кожен день за своєю ставкою')).toBeInTheDocument();
        expect(payBar(1)).toBeEnabled();
    });

    it('takes a comma and two decimals as a price', async () => {
        renderPanel();

        await pick('04.08.2026');
        await openTally();
        await userEvent.type(screen.getByLabelText(/Інша сума для цих днів/), '200,50');
        expect(screen.getByText(/Попередньо: 8 год × 200,5/)).toBeInTheDocument();
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        expect(payBar(1)).toBeEnabled();
    });

    it.each(['0', 'двісті', '200,555'])(
        'never ignores «%s»: it names the repair and holds the payment',
        async (typed) => {
            renderPanel();

            await pick('04.08.2026');
            await openTally();
            await userEvent.type(screen.getByLabelText(/Інша сума для цих днів/), typed);
            expect(screen.getByRole('alert')).toHaveTextContent(
                'Введіть суму більшу за нуль (не більше двох знаків після коми) або залиште поле порожнім',
            );
            expect(screen.queryByText(/Попередньо/)).not.toBeInTheDocument();
            expect(payBar(1)).toBeDisabled();
            expect(directorApi.payWorkerDays).not.toHaveBeenCalled();
        },
    );

    it('draws one line per rate, and the total follows the ticks', async () => {
        const low = { amount: 150, label: 'Звичайна', source: 'post' };
        const owed = [day('2026-08-03'), day('2026-08-04', { rate: low, amount: 1200 })];
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({ days: owed, unpaid: owed }),
        );
        renderPanel();

        await openTally();
        expect(screen.getByText(/Висока 180 ₴\/год × 8 год/)).toBeInTheDocument();
        expect(screen.getByText(/Звичайна 150 ₴\/год × 8 год/)).toBeInTheDocument();
        expect(screen.getByText('Разом').nextSibling).toHaveTextContent('2 640');

        await userEvent.click(screen.getAllByRole('checkbox')[1]!);
        expect(screen.queryByText(/Висока 180 ₴\/год ×/)).not.toBeInTheDocument();
        expect(screen.getByText('Разом за обрані дні').nextSibling).toHaveTextContent('1 200');
    });

    it('says what the server refused, and does not report the payment as done', async () => {
        vi.mocked(directorApi.payWorkerDays).mockRejectedValue(
            new Error('Ці дні вже оплачені: 04.08.2026'),
        );
        renderPanel();

        await pick('04.08.2026');
        await userEvent.click(payBar(1));
        await userEvent.click(await screen.findByRole('button', { name: 'Оплатити' }));

        expect(await screen.findByText('Ці дні вже оплачені: 04.08.2026')).toBeInTheDocument();
    });

    it('shows a reader the debt and no way to settle it', async () => {
        renderPanel(false);

        expect(await screen.findByText(/Не оплачено/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /^Оплатити/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /^Обрати день/ })).not.toBeInTheDocument();
        expect(screen.queryByLabelText(/Інша сума/)).not.toBeInTheDocument();
        expect(screen.queryByText('Ставка')).not.toBeInTheDocument();
    });
});

/** «Щ», decision 7: the «Ставка» block on top of a person's «Оплати». */
describe("the person's rate", () => {
    it('says the person is paid by the post', async () => {
        renderPanel();

        expect(await screen.findByText('За посадою: Висока 180 ₴/год')).toBeInTheDocument();
    });

    it('sets a personal amount from a date', async () => {
        vi.mocked(staffApi.setWorkerPayRate).mockResolvedValue({ status: 'success' });
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Задати особисту ставку' }),
        );
        await userEvent.type(screen.getByLabelText(/^Сума/), '200');
        enterDay(screen.getByLabelText('Діє з'), '2026-10-01');
        await userEvent.type(screen.getByLabelText('Примітка'), 'за стаж');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти особисту ставку' }));

        await waitFor(() =>
            expect(staffApi.setWorkerPayRate).toHaveBeenCalledWith(7, {
                amount: 200,
                valid_from: '2026-10-01',
                note: 'за стаж',
            }),
        );
    });

    it('returns to the post with an entry «за посадою», and shows the history', async () => {
        const entry = {
            amount: 200,
            valid_from: '2026-10-01',
            note: 'за стаж',
            set_by_name: 'Директор',
            set_at: '2026-10-01T10:00:00+03:00',
        };
        vi.mocked(staffApi.getWorkerPayRate).mockResolvedValue(
            payRate({
                now: { amount: 200, label: 'особиста', source: 'personal' },
                personal: entry,
                history: [{ ...entry, id: 1 }],
            }),
        );
        vi.mocked(staffApi.setWorkerPayRate).mockResolvedValue({ status: 'success' });
        renderPanel();

        expect(await screen.findByText('Особиста: 200 ₴/год з 01.10.2026')).toBeInTheDocument();
        expect(screen.getByText(/Історія ставки \(1\)/)).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Повернути ставку посади' }));
        enterDay(screen.getByLabelText('Діє з'), '2026-11-01');
        await userEvent.click(
            screen.getByRole('button', { name: 'Повернути ставку посади з 01.11.2026' }),
        );

        await waitFor(() =>
            expect(staffApi.setWorkerPayRate).toHaveBeenCalledWith(7, {
                amount: null,
                valid_from: '2026-11-01',
            }),
        );
    });

    it('offers «Скасувати запис» beside an entry that has not started, and only there', async () => {
        const started = {
            amount: 200,
            valid_from: '2026-10-01',
            note: null,
            set_by_name: 'Директор',
            set_at: '2026-10-01T10:00:00+03:00',
        };
        const future = {
            ...started,
            valid_from: '2099-11-01',
            set_at: '2026-10-17T10:00:00+03:00',
        };
        vi.mocked(staffApi.getWorkerPayRate).mockResolvedValue(
            payRate({
                now: { amount: 200, label: 'особиста', source: 'personal' },
                personal: started,
                next: { amount: 200, valid_from: '2099-11-01' },
                history: [
                    { ...future, id: 2 },
                    { ...started, id: 1 },
                ],
            }),
        );
        vi.mocked(staffApi.withdrawWorkerPayRate).mockResolvedValue({ status: 'success' });
        renderPanel();

        // The block's current line is unchanged by a future entry.
        expect(await screen.findByText('Особиста: 200 ₴/год з 01.10.2026')).toBeInTheDocument();
        const line = screen.getByText(/з 01\.11\.2099 —/);
        expect(line).toHaveTextContent('з 01.11.2099 — 200 ₴/год · ще не діє');
        const buttons = screen.getAllByRole('button', { name: 'Скасувати запис' });
        expect(buttons).toHaveLength(1);
        await userEvent.click(buttons[0]!);

        await waitFor(() =>
            expect(staffApi.withdrawWorkerPayRate).toHaveBeenCalledWith(7, '2099-11-01'),
        );
        expect(
            await screen.findByText('Скасовано запис з 01.11.2099, що ще не діяв'),
        ).toBeInTheDocument();
    });

    it('draws the rate disabled for the accountant, the reason under it', async () => {
        // export_salary without manage_pay_rates: she reads the rate she pays
        // by, who set it and its history; she changes none of it.
        const started = {
            amount: 200,
            valid_from: '2026-10-01',
            note: null,
            set_by_name: 'Директор',
            set_at: '2026-10-01T10:00:00+03:00',
        };
        vi.mocked(staffApi.getWorkerPayRate).mockResolvedValue(
            payRate({
                now: { amount: 200, label: 'особиста', source: 'personal' },
                personal: started,
                next: { amount: 200, valid_from: '2099-11-01' },
                history: [
                    { ...started, valid_from: '2099-11-01', id: 2 },
                    { ...started, id: 1 },
                ],
            }),
        );
        renderPanel(true, false, false);

        expect(await screen.findByText('Особиста: 200 ₴/год з 01.10.2026')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Задати особисту ставку' })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Повернути ставку посади' })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Скасувати запис' })).toBeDisabled();
        expect(
            screen.getByText('Змінювати ставки може той, хто має право «Ставки та правила оплати»'),
        ).toBeInTheDocument();
        expect(staffApi.setWorkerPayRate).not.toHaveBeenCalled();
        expect(staffApi.withdrawWorkerPayRate).not.toHaveBeenCalled();
    });

    it('draws the rate live, with no reason, for whoever holds the right', async () => {
        renderPanel();

        expect(await screen.findByRole('button', { name: 'Задати особисту ставку' })).toBeEnabled();
        expect(
            screen.queryByText(
                'Змінювати ставки може той, хто має право «Ставки та правила оплати»',
            ),
        ).toBeNull();
    });

    it("shows the server's refusal as it came", async () => {
        vi.mocked(staffApi.setWorkerPayRate).mockRejectedValue(
            new Error('На цю дату особиста ставка вже задана'),
        );
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Задати особисту ставку' }),
        );
        await userEvent.type(screen.getByLabelText(/^Сума/), '200');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти особисту ставку' }));

        expect(
            await screen.findByText('На цю дату особиста ставка вже задана'),
        ).toBeInTheDocument();
    });
});

/**
 * Batch «Г4», the owner's ask of 28.08.2026: pay the 14th and the 24th
 * separately, fix a day right where its money is looked at, and see why an
 * empty cell is empty.
 */
describe('picking the days to pay', () => {
    beforeEach(() => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(twoOwed());
    });

    it('pays only the ticked days, and unticks them once the payment lands', async () => {
        vi.mocked(directorApi.payWorkerDays).mockResolvedValue({ ...PAID, period: '03.08.2026' });
        renderPanel();

        await userEvent.click((await screen.findAllByRole('checkbox'))[0]!);
        await userEvent.click(payBar(1));
        await userEvent.click(await screen.findByRole('button', { name: 'Оплатити' }));

        await waitFor(() =>
            expect(directorApi.payWorkerDays).toHaveBeenCalledWith(7, ['2026-08-03'], {}),
        );
        // The selection is spent: nothing is picked, so nothing is offered.
        expect(await screen.findByRole('button', { name: 'Оплатити' })).toBeDisabled();
        expect(screen.getByText('Оберіть дні в календарі або нижче')).toBeInTheDocument();
    });

    it('names the one-off sum on the button when the field holds one, the list sum otherwise', async () => {
        renderPanel();

        await openTally();
        await userEvent.click(screen.getAllByRole('checkbox')[0]!);
        await userEvent.click(screen.getAllByRole('checkbox')[1]!);
        expect(
            screen.getByRole('button', { name: /^Оплатити 2 дн\. · 2\s880\s₴$/ }),
        ).toBeInTheDocument();

        await userEvent.type(screen.getByLabelText(/Інша сума для цих днів/), '281,25');
        expect(
            screen.getByRole('button', {
                name: /^Оплатити 2 дн\. · попередньо 4\s500\s₴$/,
            }),
        ).toBeEnabled();

        await userEvent.clear(screen.getByLabelText(/Інша сума для цих днів/));
        await userEvent.type(screen.getByLabelText(/Інша сума для цих днів/), '0');
        expect(payBar(2)).toBeDisabled();
    });

    it('offers the whole selection through «Обрати всі» and takes it back through «Очистити»', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Обрати всі' }));
        expect(payBar(2)).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Очистити' }));
        expect(screen.getByRole('button', { name: 'Оплатити' })).toBeDisabled();
    });

    it('adds a stretch of days by its two dates', async () => {
        renderPanel();

        enterDay(await screen.findByLabelText('З дати'), '2026-08-03');
        enterDay(screen.getByLabelText('По дату'), '2026-08-04');
        await userEvent.click(screen.getByRole('button', { name: 'Додати період (2 дн.)' }));

        expect(payBar(2)).toBeInTheDocument();
    });

    it('keeps the ticks when the server refuses: the days are still owed', async () => {
        vi.mocked(directorApi.payWorkerDays).mockRejectedValue(
            new Error('Ці дні вже оплачені: 03.08.2026'),
        );
        renderPanel();

        await userEvent.click((await screen.findAllByRole('checkbox'))[0]!);
        await userEvent.click(payBar(1));
        await userEvent.click(await screen.findByRole('button', { name: 'Оплатити' }));

        expect(await screen.findByText('Ці дні вже оплачені: 03.08.2026')).toBeInTheDocument();
        expect(payBar(1)).toBeInTheDocument();
    });
});

describe('a day opened from the calendar', () => {
    it('rewrites the day through the same override the dossier uses', async () => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(twoOwed());
        vi.mocked(directorApi.overrideDayAttendance).mockResolvedValue({
            status: 'success',
            message: 'Явку перезаписано в усіх бригадирів',
        });
        renderPanel(true, true);

        // «Щ-7» D1: an owed day's correction lives at its row.
        await userEvent.click(
            await screen.findByRole('button', { name: 'Змінити день 04.08.2026' }),
        );
        const hoursField = screen.getByLabelText('Годин:');
        await userEvent.clear(hoursField);
        await userEvent.type(hoursField, '6');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти 6\u00A0год' }));

        await waitFor(() =>
            expect(directorApi.overrideDayAttendance).toHaveBeenCalledWith(7, '2026-08-04', {
                is_present: true,
                hours: 6,
                minutes: 0,
                absence_reason: null,
            }),
        );
    });

    it('names who marked the day and when', async () => {
        // «Р-12»: the answer to «хто мені це поставив», where the argument is
        // actually had.
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({
                days: [
                    day('2026-08-04', {
                        marked_by: 'Шпак Жанна',
                        marked_at: '2026-08-04T14:31:00+03:00',
                    }),
                ],
                unpaid: [day('2026-08-04')],
            }),
        );
        renderPanel(true, true);

        await userEvent.click(
            await screen.findByRole('button', { name: 'Змінити день 04.08.2026' }),
        );

        expect(screen.getByText(/Відмітив Шпак Жанна/)).toBeInTheDocument();
    });

    it('says a mark has no author rather than leaving a blank', async () => {
        // A blank line reads as «nobody marked it», which is the one thing it
        // does not mean: the day is on the calendar because somebody did.
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({ days: [day('2026-08-04')], unpaid: [day('2026-08-04')] }),
        );
        renderPanel(true, true);

        await userEvent.click(
            await screen.findByRole('button', { name: 'Змінити день 04.08.2026' }),
        );

        expect(screen.getByText(/Хто відмітив, не записано/)).toBeInTheDocument();
    });

    it("relays the server's refusal in its own words", async () => {
        vi.mocked(directorApi.overrideDayAttendance).mockRejectedValue(
            new Error('Немає змін за цю дату'),
        );
        renderPanel(true, true);

        await userEvent.click(
            await screen.findByRole('button', { name: 'Відкрити день 20.08.2026' }),
        );
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти 9\u00A0год' }));

        expect(await screen.findByText('Немає змін за цю дату')).toBeInTheDocument();
    });

    it('shows the frozen receipt beside the corrected timesheet, and cancels it whole', async () => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({
                days: [
                    day('2026-08-03', {
                        paid: true,
                        payout_id: 12,
                        hours: 4,
                        receipt: { hours: 8, amount: 1440 },
                    }),
                ],
                unpaid: [],
                debt: { days: 0, hours: 0, amount: 0, oldest: null, by_rate: [] },
            }),
        );
        vi.mocked(directorApi.voidPayout).mockResolvedValue({
            status: 'success',
            days: 1,
            total_amount: 1440,
        });
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Відкрити день 03.08.2026' }),
        );
        expect(screen.getByText(/Оплачено:/)).toBeInTheDocument();
        expect(screen.getByText(/різниця залишиться видимою/)).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Скасувати виплату' }));
        // The confirm dialog repeats the label; the second one commits.
        const confirms = await screen.findAllByRole('button', { name: 'Скасувати виплату' });
        await userEvent.click(confirms[confirms.length - 1]!);

        await waitFor(() => expect(directorApi.voidPayout).toHaveBeenCalledWith(12));
    });

    it('keeps a cancelled receipt on its day, struck through, with no button («Ш-6»)', async () => {
        const cancelled = day('2026-08-03', {
            voided_receipts: [
                {
                    payout_id: 12,
                    hours: 8,
                    amount: 1440,
                    voided_at: '2026-08-10T12:00:00+03:00',
                    voided_by_name: 'Ольга Касир',
                },
            ],
        });
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({ days: [cancelled], unpaid: [cancelled] }),
        );
        // An open day is a button only where it can be corrected.
        renderPanel(true, true);

        await userEvent.click(
            await screen.findByRole('button', { name: 'Змінити день 03.08.2026' }),
        );

        const line = screen.getByText(/Чек №12:/);
        expect(line).toHaveClass('line-through');
        expect(screen.getByText('Скасовано: Ольга Касир, 10.08.2026')).toBeInTheDocument();
        expect(screen.queryByText(/Оплачено:/)).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Скасувати виплату' })).not.toBeInTheDocument();
    });

    it('marks an absence with its reason, named on the cell', async () => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({ absences: [{ date: '2026-08-05', reason: 'sick' }] }),
        );
        renderPanel();

        await screen.findByText(/Не оплачено/);
        expect(screen.getByTitle('Лікарняний')).toBeInTheDocument();
    });

    it('gives a reader no way in: cells are readings, not controls', async () => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(twoOwed());
        renderPanel(false, false);

        await screen.findByText(/Не оплачено/);
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /^Змінити день/ })).not.toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Відкрити день 04.08.2026' }),
        ).not.toBeInTheDocument();
    });
});

/**
 * «Щ-7» (P-162): the calendar is where the days to pay are picked — a press
 * per day, a mouse or pen sweep, Shift to extend, a finger only taps; the bar
 * under it names the days and the sum it will pay.
 */
describe('the calendar is the picker («Щ-7»)', () => {
    /** 03 owed, 04 paid, 05 and 06 owed — a sweep has a paid day to pass over. */
    const gapped = () => {
        const owed = [
            day('2026-08-03'),
            day('2026-08-05', { amount: 1200 }),
            day('2026-08-06', { amount: 1000 }),
        ];
        return payload({
            days: [
                owed[0]!,
                day('2026-08-04', {
                    paid: true,
                    payout_id: 9,
                    receipt: {
                        hours: 8,
                        amount: 1440,
                        days: 3,
                        days_phrase: '01.08, 02.08, 04.08.2026',
                        total: 4320,
                    },
                }),
                owed[1]!,
                owed[2]!,
            ],
            unpaid: owed,
            debt: { days: 3, hours: 24, amount: 3640, oldest: '2026-08-03', by_rate: [] },
        });
    };
    const cell = (date: string) =>
        screen.getByRole('button', { name: `Обрати день ${date} до оплати` });

    beforeEach(() => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(gapped());
    });

    it('ticks an owed day and its row with one press, and takes both back with the next', async () => {
        renderPanel(true, true);

        await pick('03.08.2026');
        expect(cell('03.08.2026')).toHaveAttribute('aria-pressed', 'true');
        // The tick in the corner: the pick is never carried by colour alone.
        expect(within(cell('03.08.2026')).getByTestId('cell-tick')).toBeInTheDocument();
        expect(screen.getAllByRole('checkbox')[0]).toBeChecked();
        // The press picked; it did not open the day's window.
        expect(screen.queryByRole('dialog')).toBeNull();

        await pick('03.08.2026');
        expect(cell('03.08.2026')).toHaveAttribute('aria-pressed', 'false');
        expect(within(cell('03.08.2026')).queryByTestId('cell-tick')).toBeNull();
        expect(screen.getAllByRole('checkbox')[0]).not.toBeChecked();
    });

    it('follows the tick list on the calendar: one selection', async () => {
        renderPanel();

        await userEvent.click((await screen.findAllByRole('checkbox'))[1]!);
        expect(cell('05.08.2026')).toHaveAttribute('aria-pressed', 'true');
    });

    it('opens the receipt of a paid day, naming exactly the days it settled', async () => {
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Відкрити день 04.08.2026' }),
        );
        expect(screen.getByText(/Оплачено:/)).toBeInTheDocument();
        expect(screen.getByText(/Чек №9: 3 дн\. · 01\.08, 02\.08, 04\.08\.2026/)).toHaveTextContent(
            '4 320',
        );
    });

    it('says the last pressed day under the calendar, also when the press took the tick away', async () => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({
                ...gapped(),
                days: gapped().days.map((one) =>
                    one.date === '2026-08-03' ? { ...one, marked_by: 'Шпак Жанна' } : one,
                ),
            }),
        );
        renderPanel(true, true);
        await screen.findByText(/Не оплачено/);
        expect(screen.queryByTestId('pressed-day')).toBeNull();

        await pick('03.08.2026');
        const line = screen.getByTestId('pressed-day');
        expect(line).toHaveTextContent(
            'понеділок, 3 серпня · 8 год × 180 ₴ = 1 440 ₴ · Явка: Шпак Жанна',
        );
        await pick('06.08.2026');
        expect(screen.getByTestId('pressed-day')).toHaveTextContent(
            /^четвер, 6 серпня · 8 год × 180 ₴ = 1 000 ₴/,
        );
        // The press that takes the tick away still moves the line to its day.
        await pick('03.08.2026');
        expect(cell('03.08.2026')).toHaveAttribute('aria-pressed', 'false');
        expect(screen.getByTestId('pressed-day')).toHaveTextContent(/^понеділок, 3 серпня/);

        await userEvent.click(
            within(screen.getByTestId('pressed-day')).getByRole('button', {
                name: 'Змінити години',
            }),
        );
        const dialog = await screen.findByRole('dialog', { name: 'Понеділок, 3 серпня' });
        expect(within(dialog).getByLabelText('Годин:')).toHaveValue(8);
        expect(within(dialog).getByTestId('pay-day-change')).toHaveTextContent(
            'Було 8 год, 1 440 ₴. Стане 8 год × 180 ₴ = 1 440 ₴.',
        );
    });

    it('a shipped day opened from the line asks its reason in the same window', async () => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({
                ...gapped(),
                days: gapped().days.map((one) =>
                    one.date === '2026-08-03' ? { ...one, exported: true } : one,
                ),
                shipped_days: {
                    '2026-08-03': {
                        exported_at: '2026-08-03T17:40:00+03:00',
                        triggered_by_name: null,
                        revision: 1,
                        next_revision: 2,
                        file_name: 'Табель_03.08.2026.xlsx',
                    },
                },
                may_correct_exported: true,
            }),
        );
        renderPanel(true, true);
        await pick('03.08.2026');
        await userEvent.click(screen.getByRole('button', { name: 'Змінити години' }));
        const dialog = await screen.findByRole('dialog', { name: 'Понеділок, 3 серпня' });
        expect(within(dialog).getByText(/Табель за 03\.08\.2026 зведено/)).toBeVisible();
        expect(within(dialog).getByLabelText('Причина')).toBeVisible();
        expect(within(dialog).getByRole('button', { name: 'Зберегти 8\u00A0год' })).toBeDisabled();
    });

    it('a reader sees the pressed day without «Змінити години»', async () => {
        renderPanel();
        await pick('05.08.2026');
        expect(screen.getByTestId('pressed-day')).toHaveTextContent(/^середа, 5 серпня/);
        expect(screen.queryByRole('button', { name: 'Змінити години' })).toBeNull();
    });

    it('picks the two owed days of a drag over owed, paid, owed — and opens nothing', async () => {
        renderPanel();
        await screen.findByText(/Не оплачено/);

        fireEvent.pointerDown(cell('03.08.2026'), { pointerType: 'mouse', button: 0 });
        fireEvent.pointerEnter(screen.getByRole('button', { name: 'Відкрити день 04.08.2026' }), {
            pointerType: 'mouse',
        });
        fireEvent.pointerEnter(cell('05.08.2026'), { pointerType: 'mouse' });
        fireEvent.pointerUp(window, { pointerType: 'mouse' });
        // After the release a crossing changes nothing.
        fireEvent.pointerEnter(cell('06.08.2026'), { pointerType: 'mouse' });

        expect(cell('03.08.2026')).toHaveAttribute('aria-pressed', 'true');
        expect(cell('05.08.2026')).toHaveAttribute('aria-pressed', 'true');
        expect(cell('06.08.2026')).toHaveAttribute('aria-pressed', 'false');
        expect(screen.queryByText(/Оплачено:/)).toBeNull();
        expect(screen.getByTestId('pay-bar-sum')).toHaveTextContent('До оплати: 2 дн. · 2 640 ₴');
    });

    it('unpicks along a drag that starts on a picked day', async () => {
        renderPanel();
        await pick('03.08.2026');
        await pick('05.08.2026');

        fireEvent.pointerDown(cell('03.08.2026'), { pointerType: 'mouse', button: 0 });
        fireEvent.pointerEnter(cell('05.08.2026'), { pointerType: 'mouse' });
        fireEvent.pointerUp(window, { pointerType: 'mouse' });

        expect(cell('03.08.2026')).toHaveAttribute('aria-pressed', 'false');
        expect(cell('05.08.2026')).toHaveAttribute('aria-pressed', 'false');
    });

    it('never starts a sweep from a finger: a touch only taps', async () => {
        renderPanel();
        await screen.findByText(/Не оплачено/);

        fireEvent.pointerDown(cell('03.08.2026'), { pointerType: 'touch', button: 0 });
        fireEvent.pointerEnter(cell('05.08.2026'), { pointerType: 'touch' });
        fireEvent.pointerUp(window, { pointerType: 'touch' });
        expect(cell('03.08.2026')).toHaveAttribute('aria-pressed', 'false');
        expect(cell('05.08.2026')).toHaveAttribute('aria-pressed', 'false');

        // The tap's click is what picks the day.
        fireEvent.click(cell('03.08.2026'), { detail: 1 });
        expect(cell('03.08.2026')).toHaveAttribute('aria-pressed', 'true');
        expect(cell('05.08.2026')).toHaveAttribute('aria-pressed', 'false');
    });

    it('extends from the last pressed day with Shift, passing over the paid one', async () => {
        renderPanel();
        await pick('03.08.2026');

        fireEvent.pointerDown(cell('06.08.2026'), {
            pointerType: 'mouse',
            button: 0,
            shiftKey: true,
        });
        fireEvent.pointerUp(window, { pointerType: 'mouse' });

        expect(cell('03.08.2026')).toHaveAttribute('aria-pressed', 'true');
        expect(cell('05.08.2026')).toHaveAttribute('aria-pressed', 'true');
        expect(cell('06.08.2026')).toHaveAttribute('aria-pressed', 'true');
        expect(screen.getByTestId('pay-bar-sum')).toHaveTextContent('До оплати: 3 дн. · 3 640 ₴');
    });

    it('holds the bar inactive with nothing picked, and says where to pick', async () => {
        renderPanel();

        expect(await screen.findByText('Оберіть дні в календарі або нижче')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Оплатити' })).toBeDisabled();
    });

    it('carries the picked days and their sum into the confirm and the toast', async () => {
        vi.mocked(directorApi.payWorkerDays).mockResolvedValue({
            ...PAID,
            days: 2,
            total_amount: 2440,
            period: '03.08.2026–06.08.2026',
            days_phrase: '03.08, 06.08.2026',
            rates: 'ставки: Висока 180 ₴/год × 16 год',
        });
        renderPanel();

        await pick('03.08.2026');
        await pick('06.08.2026');
        // The bar's sum is the sum of the picked days' amounts as the server sent them.
        expect(screen.getByTestId('pay-bar-sum')).toHaveTextContent('До оплати: 2 дн. · 2 440 ₴');
        await userEvent.click(payBar(2));

        const dialog = await screen.findByRole('dialog');
        expect(
            within(dialog).getByText('Іваненко Іван Іванович: 2 дн., 03.08, 06.08.2026'),
        ).toBeInTheDocument();
        expect(within(dialog).getByText(/До оплати: 2\s440\s₴\./)).toBeInTheDocument();
        expect(within(dialog).queryByText(/лише обрані дні/)).toBeNull();
        await userEvent.click(within(dialog).getByRole('button', { name: 'Оплатити' }));

        await waitFor(() =>
            expect(directorApi.payWorkerDays).toHaveBeenCalledWith(
                7,
                ['2026-08-03', '2026-08-06'],
                {},
            ),
        );
        expect(
            await screen.findByText(/Оплачено 2 дн\. за 03\.08, 06\.08\.2026: 2\s440\s₴/),
        ).toBeInTheDocument();
    });
});

/**
 * «БХ-5»: the person page claims a debt only from the date payouts are
 * recorded from. The list a payout is made from keeps every unsettled day.
 */
describe('WorkerPaymentsPanel and the date payouts are recorded from', () => {
    it('claims no debt with no date and still lets an old day be paid', async () => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({
                payouts_from: null,
                days: [
                    day('2026-08-03', { paid: true, pay_state: 'paid' }),
                    day('2026-08-04', { pay_state: 'untracked' }),
                ],
                unpaid: [day('2026-08-04', { pay_state: 'untracked' })],
                debt: { days: 0, hours: 0, amount: 0, oldest: null, by_rate: [] },
            }),
        );
        const { container } = renderPanel();

        expect(
            await screen.findByText('Виплати в системі не ведуться - борг не рахується.'),
        ).toBeInTheDocument();
        expect(screen.queryByText('Усі відпрацьовані дні оплачені')).toBeNull();
        expect(container).not.toHaveTextContent(/не оплачено/i);
        expect(screen.getByText(/до обліку виплат/)).toBeInTheDocument();
        await userEvent.click(
            screen.getByRole('button', {
                name: 'Обрати день 04.08.2026 до оплати, до обліку виплат',
            }),
        );
        expect(payBar(1)).toBeEnabled();
    });

    it('says all is paid only when a date is set and nothing is owed', async () => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({
                payouts_from: '2026-08-10',
                days: [day('2026-08-03', { paid: true, pay_state: 'paid' })],
                unpaid: [],
                debt: { days: 0, hours: 0, amount: 0, oldest: null, by_rate: [] },
            }),
        );
        renderPanel();

        expect(await screen.findByText('Усі відпрацьовані дні оплачені')).toBeInTheDocument();
    });

    it('counts the owed days with a date', async () => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({ payouts_from: '2026-08-04' }),
        );
        renderPanel();

        expect(await screen.findByText(/Не оплачено/)).toHaveTextContent(
            'Не оплачено 1 дн. (8 год), з 04.08.2026',
        );
    });
});
