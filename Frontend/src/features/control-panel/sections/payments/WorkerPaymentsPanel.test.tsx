import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import WorkerPaymentsPanel from './WorkerPaymentsPanel';
import { directorApi, type WorkerPayments } from '@/api/director.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getWorkerPayments: vi.fn(),
        payWorkerDays: vi.fn(),
        overrideDayAttendance: vi.fn(),
        voidPayout: vi.fn(),
    },
}));

const day = (date: string, over: Partial<WorkerPayments['days'][number]> = {}) => ({
    date,
    hours: 8,
    spec_code: 'welder',
    spec_label: 'Зварник',
    amount: 1440,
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
    rates: { rate_high: 180, rate_low: 150, source: 'розрахунок 01.07.2026–31.07.2026' },
    days: [day('2026-08-03', { paid: true }), day('2026-08-04')],
    absences: [],
    unpaid: [day('2026-08-04')],
    debt: { days: 1, hours: 8, amount: 1440, oldest: '2026-08-04' },
    ...over,
});

function renderPanel(canPay = true, canOverride = false) {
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
    return render(<WorkerPaymentsPanel workerId={7} canPay={canPay} canOverride={canOverride} />, {
        wrapper,
    });
}

/** Two owed days, so a partial selection has something to leave out. */
const twoOwed = () =>
    payload({
        days: [day('2026-08-03'), day('2026-08-04')],
        unpaid: [day('2026-08-03'), day('2026-08-04')],
        debt: { days: 2, hours: 16, amount: 2880, oldest: '2026-08-03' },
    });

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(payload());
});

describe('WorkerPaymentsPanel', () => {
    it('names the debt in days, hours and money', async () => {
        renderPanel();

        expect(await screen.findByText(/Не оплачено/)).toBeInTheDocument();
        expect(screen.getByText(/1 440 ₴/)).toBeInTheDocument();
    });

    it('says so plainly when everything is settled, and offers nothing to press', async () => {
        vi.mocked(directorApi.getWorkerPayments).mockResolvedValue(
            payload({ unpaid: [], debt: { days: 0, hours: 0, amount: 0, oldest: null } }),
        );
        renderPanel();

        expect(await screen.findByText('Усі відпрацьовані дні оплачені')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Оплатити зараз/ })).not.toBeInTheDocument();
    });

    it('lists the unpaid days one by one when asked to work the total out', async () => {
        renderPanel();
        await userEvent.click(await screen.findByRole('button', { name: 'Розрахувати зараз' }));

        expect(screen.getByText(/04\.08 · Зварник · 8 год/)).toBeInTheDocument();
    });

    it('sends the dates and the rates, and never an amount', async () => {
        vi.mocked(directorApi.payWorkerDays).mockResolvedValue({
            status: 'success',
            payout_id: 3,
            days: 1,
            total_amount: 1440,
            period: '04.08.2026',
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Оплатити зараз/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Оплатити' }));

        await waitFor(() =>
            expect(directorApi.payWorkerDays).toHaveBeenCalledWith(7, ['2026-08-04'], 180, 150),
        );
    });

    it('pays at the rates that were typed over the suggestion', async () => {
        vi.mocked(directorApi.payWorkerDays).mockResolvedValue({
            status: 'success',
            payout_id: 3,
            days: 1,
            total_amount: 1600,
            period: '04.08.2026',
        });
        renderPanel();

        const high = await screen.findByLabelText('Висока ставка');
        await userEvent.clear(high);
        await userEvent.type(high, '200');
        await userEvent.click(screen.getByRole('button', { name: /Оплатити зараз/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Оплатити' }));

        await waitFor(() =>
            expect(directorApi.payWorkerDays).toHaveBeenCalledWith(7, ['2026-08-04'], 200, 150),
        );
    });

    it('says what the server refused, and does not report the payment as done', async () => {
        vi.mocked(directorApi.payWorkerDays).mockRejectedValue(
            new Error('Ці дні вже оплачені: 04.08.2026'),
        );
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Оплатити зараз/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Оплатити' }));

        expect(await screen.findByText('Ці дні вже оплачені: 04.08.2026')).toBeInTheDocument();
    });

    it('shows a reader the debt and no way to settle it', async () => {
        renderPanel(false);

        expect(await screen.findByText(/Не оплачено/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Оплатити зараз/ })).not.toBeInTheDocument();
        expect(screen.queryByLabelText('Висока ставка')).not.toBeInTheDocument();
    });

    it('names where the suggested rates came from', async () => {
        renderPanel();

        expect(await screen.findByText('З: розрахунок 01.07.2026–31.07.2026')).toBeInTheDocument();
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
        vi.mocked(directorApi.payWorkerDays).mockResolvedValue({
            status: 'success',
            payout_id: 3,
            days: 1,
            total_amount: 1440,
            period: '03.08.2026',
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Розрахувати зараз' }));
        await userEvent.click(screen.getAllByRole('checkbox')[0]!);
        await userEvent.click(screen.getByRole('button', { name: /Оплатити вибрані: 1 дн\./ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Оплатити' }));

        await waitFor(() =>
            expect(directorApi.payWorkerDays).toHaveBeenCalledWith(7, ['2026-08-03'], 180, 150),
        );
        // The selection is spent: the next press offers the whole debt again.
        expect(await screen.findByRole('button', { name: 'Оплатити зараз' })).toBeInTheDocument();
    });

    it('offers the whole selection through «Обрати всі» and takes it back through «Очистити»', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Розрахувати зараз' }));
        await userEvent.click(screen.getByRole('button', { name: 'Обрати всі' }));
        expect(
            screen.getByRole('button', { name: /Оплатити вибрані: 2 дн\./ }),
        ).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Очистити' }));
        expect(screen.getByRole('button', { name: 'Оплатити зараз' })).toBeInTheDocument();
    });

    it('adds a stretch of days by its two dates', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Розрахувати зараз' }));
        fireEvent.change(screen.getByLabelText('З дати'), { target: { value: '2026-08-03' } });
        fireEvent.change(screen.getByLabelText('По дату'), { target: { value: '2026-08-04' } });
        await userEvent.click(screen.getByRole('button', { name: 'Додати період (2 дн.)' }));

        expect(
            screen.getByRole('button', { name: /Оплатити вибрані: 2 дн\./ }),
        ).toBeInTheDocument();
    });

    it('keeps the ticks when the server refuses: the days are still owed', async () => {
        vi.mocked(directorApi.payWorkerDays).mockRejectedValue(
            new Error('Ці дні вже оплачені: 03.08.2026'),
        );
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Розрахувати зараз' }));
        await userEvent.click(screen.getAllByRole('checkbox')[0]!);
        await userEvent.click(screen.getByRole('button', { name: /Оплатити вибрані: 1 дн\./ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Оплатити' }));

        expect(await screen.findByText('Ці дні вже оплачені: 03.08.2026')).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: /Оплатити вибрані: 1 дн\./ }),
        ).toBeInTheDocument();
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

        await userEvent.click(
            await screen.findByRole('button', { name: 'Відкрити день 04.08.2026' }),
        );
        const hoursField = screen.getByLabelText('Годин:');
        await userEvent.clear(hoursField);
        await userEvent.type(hoursField, '6');
        await userEvent.click(
            screen.getByRole('button', { name: 'Перезаписати явку в усіх бригадирів' }),
        );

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
            await screen.findByRole('button', { name: 'Відкрити день 04.08.2026' }),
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
            await screen.findByRole('button', { name: 'Відкрити день 04.08.2026' }),
        );

        expect(screen.getByText(/Хто відмітив — не записано/)).toBeInTheDocument();
    });

    it("relays the server's refusal in its own words", async () => {
        vi.mocked(directorApi.overrideDayAttendance).mockRejectedValue(
            new Error('Немає змін за цю дату'),
        );
        renderPanel(true, true);

        await userEvent.click(
            await screen.findByRole('button', { name: 'Відкрити день 20.08.2026' }),
        );
        await userEvent.click(
            screen.getByRole('button', { name: 'Перезаписати явку в усіх бригадирів' }),
        );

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
                debt: { days: 0, hours: 0, amount: 0, oldest: null },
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
            await screen.findByRole('button', { name: 'Відкрити день 03.08.2026' }),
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

        await userEvent.click(await screen.findByRole('button', { name: 'Розрахувати зараз' }));
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Відкрити день 04.08.2026' }),
        ).not.toBeInTheDocument();
    });
});
