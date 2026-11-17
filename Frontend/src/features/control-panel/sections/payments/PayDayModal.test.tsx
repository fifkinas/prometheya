import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { directorApi } from '@/api/director.api';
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
    'Явку перезаписано; корекція №2 формується — файл з’явиться на Drive за хвилину, керівники отримають повідомлення';

function renderModal() {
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
            date="2026-10-28"
            day={undefined}
            absenceReason={undefined}
            canOverride
            canPay={false}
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

        await user.click(
            screen.getByRole('button', { name: 'Перезаписати явку в усіх бригадирів' }),
        );

        expect(await screen.findByText(/Табель за 28\.10\.2026 зведено/)).toBeInTheDocument();
        expect(screen.getByText(/автоматично/)).toBeInTheDocument();
        expect(screen.getByText(/Табель_28\.10\.2026\.xlsx/)).toBeInTheDocument();
        expect(screen.getByText('Що станеться:')).toBeInTheDocument();
        expect(screen.getByText(/1620|1 620/)).toBeInTheDocument();
        // The old button gives way to the one that says what it does.
        expect(
            screen.queryByRole('button', { name: 'Перезаписати явку в усіх бригадирів' }),
        ).not.toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'Перезаписати і сформувати корекцію №2' }),
        ).toBeDisabled();
        // The refusal is said once, in the modal — not again as a toast.
        expect(screen.queryByText(EXPORTED.detail)).not.toBeInTheDocument();
    });

    it('sends the reason with the confirmation and then says what is happening', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.overrideDayAttendance)
            .mockRejectedValueOnce(new ApiError(409, EXPORTED))
            .mockResolvedValueOnce({ status: 'success', message: DONE });
        const { onClose } = renderModal();

        await user.click(
            screen.getByRole('button', { name: 'Перезаписати явку в усіх бригадирів' }),
        );
        await user.type(await screen.findByLabelText('Причина'), 'лікарняний після зведення');
        await user.click(
            screen.getByRole('button', { name: 'Перезаписати і сформувати корекцію №2' }),
        );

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

        await user.click(
            screen.getByRole('button', { name: 'Перезаписати явку в усіх бригадирів' }),
        );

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

        await user.click(
            screen.getByRole('button', { name: 'Перезаписати явку в усіх бригадирів' }),
        );

        expect(await screen.findAllByText(words)).toHaveLength(1);
        expect(screen.getByRole('alert')).toHaveTextContent(words);
    });
});
