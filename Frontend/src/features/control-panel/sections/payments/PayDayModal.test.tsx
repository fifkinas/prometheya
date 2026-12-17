import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { directorApi, type ShippedDay } from '@/api/director.api';
import type { PayDay } from '@/api/payments.schema';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import PayDayModal from './PayDayModal';

vi.mock('@/api/director.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/director.api')>();
    return {
        ...actual,
        directorApi: { overrideDayAttendance: vi.fn(), voidPayout: vi.fn() },
    };
});

/** The 409 a holder of «correct_exported_day» gets for a shipped day. */
const EXPORTED = {
    code: 'day_exported',
    detail: 'Табель за 28.10.2026 вже зведено. Підтвердіть зміну.',
    work_date: '2026-10-28',
    exported_at: '2026-10-28T17:40:00+02:00',
    triggered_by_name: null,
    revision: 1,
    next_revision: 2,
    files: [{ name: 'Табель_28.10.2026.xlsx', link: null }],
    worker_name: 'Бражник Станіслав',
    before: { is_present: true, hours: 9, minutes: 0 },
    after: { is_present: true, hours: 5, minutes: 0 },
    pay_before: 1620,
    pay_after: 900,
};

const DONE =
    'Явку перезаписано; корекція №2 формується, файл з’явиться на Drive за хвилину, керівники отримають повідомлення';

/** Wednesday, 2 December: 9 hours at 150 ₴ («Р-27y», picture p1). */
const DAY: PayDay = {
    date: '2026-12-02',
    hours: 9,
    spec_code: 'solderer',
    spec_label: 'Паяльщик',
    amount: 1350,
    rate: { amount: 150, label: 'Паяльщик', source: 'spec' },
    paid: false,
    pay_state: 'owed',
    payout_id: null,
    receipt: null,
    marked_by: 'Коваленко Олег',
    marked_at: '2026-12-02T18:00:00+02:00',
};

const SHIPPED: ShippedDay = {
    exported_at: '2026-12-02T17:40:00+02:00',
    triggered_by_name: 'Головна Бухгалтерка',
    revision: 1,
    next_revision: 2,
    file_name: 'Табель_02.12.2026.xlsx',
};

interface Opened {
    date?: string;
    day?: PayDay;
    shipped?: ShippedDay;
    mayCorrectShipped?: boolean;
    canPay?: boolean;
    startEditing?: boolean;
}

function renderModal(opened: Opened = {}) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const onClose = vi.fn();
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    render(
        <PayDayModal
            workerId={7}
            workerName="Бражник Станіслав"
            date={opened.date ?? '2026-10-28'}
            day={opened.day}
            absenceReason={undefined}
            canOverride
            canPay={opened.canPay ?? false}
            shipped={opened.shipped}
            mayCorrectShipped={opened.mayCorrectShipped}
            startEditing={opened.startEditing ?? false}
            onClose={onClose}
        />,
        { wrapper },
    );
    return { onClose };
}

describe('PayDayModal on a blank day', () => {
    it('opens as the ordinary 9-hour present day, as the dossier form does', () => {
        renderModal();

        expect(screen.getByLabelText('Годин:')).toHaveValue(9);
        expect(screen.getByLabelText('Хвилин:')).toHaveValue(null);
    });
});

describe('PayDayModal on a day already on Drive («Х-9»)', () => {
    beforeEach(() => {
        vi.mocked(directorApi.overrideDayAttendance).mockReset();
    });

    it('draws the consequences inline, with one button and no toast', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.overrideDayAttendance).mockRejectedValueOnce(
            new ApiError(409, EXPORTED),
        );
        renderModal();

        await user.click(screen.getByRole('button', { name: 'Зберегти 9\u00A0год' }));

        expect(await screen.findByText(/Табель за 28\.10\.2026 зведено/)).toBeInTheDocument();
        expect(screen.getByText(/автоматично/)).toBeInTheDocument();
        expect(screen.getByText(/Табель_28\.10\.2026\.xlsx/)).toBeInTheDocument();
        expect(screen.getByText('Що станеться:')).toBeInTheDocument();
        expect(screen.getByText(/1620|1 620/)).toBeInTheDocument();
        // Still one press, now red and waiting for the reason.
        expect(screen.getByRole('button', { name: 'Зберегти 9\u00A0год' })).toBeDisabled();
        expect(
            screen.queryByRole('button', { name: /^Перезаписати і сформувати/ }),
        ).not.toBeInTheDocument();
        // The refusal is said once, in the modal, not again as a toast.
        expect(screen.queryByText(EXPORTED.detail)).not.toBeInTheDocument();
    });

    it('sends the reason with the confirmation and then says what is happening', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.overrideDayAttendance)
            .mockRejectedValueOnce(new ApiError(409, EXPORTED))
            .mockResolvedValueOnce({ status: 'success', message: DONE });
        const { onClose } = renderModal();

        await user.click(screen.getByRole('button', { name: 'Зберегти 9\u00A0год' }));
        await user.type(await screen.findByLabelText('Причина'), 'лікарняний після зведення');
        await user.click(screen.getByRole('button', { name: 'Зберегти 9\u00A0год' }));

        await waitFor(() =>
            expect(directorApi.overrideDayAttendance).toHaveBeenLastCalledWith(
                7,
                '2026-10-28',
                expect.objectContaining({
                    confirm_correction: true,
                    reason: 'лікарняний після зведення',
                }),
            ),
        );
        expect(await screen.findByRole('status')).toHaveTextContent(DONE);
        expect(onClose).not.toHaveBeenCalled();
    });

    it('leaves the money line out when the person has no rate', async () => {
        const user = userEvent.setup();
        const unpriced: Partial<typeof EXPORTED> = { ...EXPORTED };
        delete unpriced.pay_before;
        delete unpriced.pay_after;
        vi.mocked(directorApi.overrideDayAttendance).mockRejectedValueOnce(
            new ApiError(409, unpriced),
        );
        renderModal();

        await user.click(screen.getByRole('button', { name: 'Зберегти 9\u00A0год' }));

        expect(await screen.findByText('Що станеться:')).toBeInTheDocument();
        expect(screen.getAllByRole('listitem')).toHaveLength(3);
    });

    it('says any other refusal inline, once', async () => {
        const user = userEvent.setup();
        const words =
            'Табель за 28.10.2026 вже зведено. Зміну після зведення вносить директор, керівник зміни або програміст з картки людини';
        vi.mocked(directorApi.overrideDayAttendance).mockRejectedValueOnce(
            new ApiError(409, { detail: words }),
        );
        renderModal();

        await user.click(screen.getByRole('button', { name: 'Зберегти 9\u00A0год' }));

        expect(await screen.findAllByText(words)).toHaveLength(1);
        expect(screen.getByRole('alert')).toHaveTextContent(words);
    });
});

describe('PayDayModal says the change before it is saved («Р-27y»)', () => {
    beforeEach(() => {
        vi.mocked(directorApi.overrideDayAttendance).mockReset();
    });

    it('titles the day, says «Було … Стане …» and the button names the act', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.overrideDayAttendance).mockResolvedValueOnce({
            status: 'success',
            message: 'Явку збережено',
        });
        const { onClose } = renderModal({ date: '2026-12-02', day: DAY });

        expect(screen.getByRole('dialog', { name: 'Середа, 2 грудня' })).toBeInTheDocument();
        expect(screen.getByText('Бражник Станіслав')).toBeInTheDocument();
        expect(screen.getByText(/^Паяльщик · 9 год, 1 350 ₴$/)).toBeInTheDocument();
        const change = screen.getByTestId('pay-day-change');
        expect(change).toHaveTextContent('Було 9 год, 1 350 ₴.');
        expect(change).toHaveTextContent('Стане 9 год × 150 ₴ = 1 350 ₴.');

        const field = screen.getByLabelText('Годин:');
        await user.clear(field);
        await user.type(field, '8');
        expect(change).toHaveTextContent('Стане 8 год × 150 ₴ = 1 200 ₴.');
        expect(screen.getByText('Відмітки бригадирів за цей день буде замінено.')).toBeVisible();
        expect(
            screen.queryByRole('button', { name: 'Перезаписати явку в усіх бригадирів' }),
        ).toBeNull();
        expect(screen.queryByText('Корекція явки (всі бригадири)')).toBeNull();

        await user.click(screen.getByRole('button', { name: 'Зберегти 8\u00A0год' }));
        await waitFor(() =>
            expect(directorApi.overrideDayAttendance).toHaveBeenCalledWith(7, '2026-12-02', {
                is_present: true,
                hours: 8,
                minutes: 0,
                absence_reason: null,
            }),
        );
        await waitFor(() => expect(onClose).toHaveBeenCalled());
    });

    it('an absence is named by the button, with no money promised', async () => {
        const user = userEvent.setup();
        renderModal({ date: '2026-12-02', day: DAY });
        await user.click(screen.getByRole('button', { name: 'Відсутній' }));
        expect(screen.getByTestId('pay-day-change')).toHaveTextContent('Стане: відсутній.');
        expect(screen.getByRole('button', { name: 'Зберегти: відсутній' })).toBeEnabled();
    });

    it('a day without a row shows no money until it is saved', () => {
        renderModal({ date: '2026-12-02' });
        const change = screen.getByTestId('pay-day-change');
        expect(change).toHaveTextContent('Стане 9 год.');
        expect(change).not.toHaveTextContent('₴');
    });

    it('a shipped day asks the reason at once and saves with one red press', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.overrideDayAttendance).mockResolvedValueOnce({
            status: 'success',
            message: DONE,
        });
        renderModal({
            date: '2026-12-02',
            day: { ...DAY, exported: true },
            shipped: SHIPPED,
            mayCorrectShipped: true,
        });

        expect(screen.getByText(/Табель за 02\.12\.2026 зведено/)).toBeInTheDocument();
        expect(screen.getByText(/Головна Бухгалтерка/)).toBeInTheDocument();
        const field = screen.getByLabelText('Годин:');
        await user.clear(field);
        await user.type(field, '8');
        const save = screen.getByRole('button', { name: 'Зберегти 8\u00A0год' });
        expect(save).toBeDisabled();
        await user.type(screen.getByLabelText('Причина'), 'лікарняний після зведення');
        expect(save).toBeEnabled();
        await user.click(save);

        await waitFor(() =>
            expect(directorApi.overrideDayAttendance).toHaveBeenCalledWith(
                7,
                '2026-12-02',
                expect.objectContaining({
                    hours: 8,
                    confirm_correction: true,
                    reason: 'лікарняний після зведення',
                }),
            ),
        );
        expect(directorApi.overrideDayAttendance).toHaveBeenCalledTimes(1);
        expect(await screen.findByRole('status')).toHaveTextContent(DONE);
    });

    it('a shipped day says who may change it to a reader without the right', () => {
        renderModal({
            date: '2026-12-02',
            day: { ...DAY, exported: true },
            shipped: SHIPPED,
            mayCorrectShipped: false,
        });
        expect(screen.getByRole('note')).toHaveTextContent(
            'Табель за 02.12.2026 вже зведено. Зміну після зведення вносить директор, керівник зміни або програміст з картки людини.',
        );
        expect(screen.queryByLabelText('Причина')).toBeNull();
        expect(screen.getByRole('button', { name: 'Зберегти 9\u00A0год' })).toBeDisabled();
    });

    it('a paid day opens its receipt; «Змінити години» says the receipt will not change', async () => {
        const user = userEvent.setup();
        renderModal({
            date: '2026-12-02',
            canPay: true,
            day: {
                ...DAY,
                paid: true,
                pay_state: 'paid',
                payout_id: 41,
                receipt: {
                    hours: 9,
                    amount: 1350,
                    days: 3,
                    days_phrase: '1-3 грудня',
                    total: 4050,
                },
            },
        });

        expect(screen.getByText(/Оплачено: 1 350 ₴/)).toBeInTheDocument();
        expect(screen.getByText(/Чек №41: 3 дн\. · 1-3 грудня · 4 050 ₴/)).toBeVisible();
        expect(screen.getByRole('button', { name: 'Скасувати виплату' })).toBeInTheDocument();
        expect(screen.queryByLabelText('Годин:')).toBeNull();

        await user.click(screen.getByRole('button', { name: 'Змінити години' }));
        const field = screen.getByLabelText('Годин:');
        await user.clear(field);
        await user.type(field, '8');
        expect(
            screen.getByText(
                'Цей день уже оплачено чеком №41: чек не зміниться, різниця 150 ₴ залишиться видимою.',
            ),
        ).toBeVisible();
    });
});
