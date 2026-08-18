/**
 * The correction path through «Зведення та вивантаження».
 *
 * An exported day used to be a dead end: the panel said nothing about what had
 * already gone to Drive, and the only way out of the freeze was an UPDATE typed
 * into the database. These tests pin what the panel now offers instead — the
 * unlock, the history, and the button changing its mind once a correction is
 * pending.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import ExportPanel from './ExportPanel';
import { directorApi, type DayExportState } from '@/api/director.api';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getDayExportState: vi.fn(),
        reopenExportedDay: vi.fn(),
        runDailyExport: vi.fn(),
        resetDayAttendance: vi.fn(),
        downloadAttendanceMerge: vi.fn(),
        downloadOutputMerge: vi.fn(),
    },
}));

const FROZEN: DayExportState = {
    work_date: '2026-08-17',
    is_exported: true,
    is_reopened: false,
    closed_shifts: 0,
    last_revision: 1,
    next_revision: 2,
    exports: [
        {
            revision: 1,
            file_name: 'Глобальний_Звіт_2026-08-17.xlsx',
            drive_link: 'https://drive.example/report',
            worklog_file_name: null,
            worklog_link: null,
            created_at: '2026-08-17T17:40:00+03:00',
        },
    ],
};

const CLEAN: DayExportState = {
    work_date: '2026-08-17',
    is_exported: false,
    is_reopened: false,
    closed_shifts: 2,
    last_revision: null,
    next_revision: 1,
    exports: [],
};

function renderPanel(canRunFinalMerge = true) {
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
    return render(<ExportPanel liveShifts={[]} canRunFinalMerge={canRunFinalMerge} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getDayExportState).mockResolvedValue(CLEAN);
    vi.mocked(directorApi.reopenExportedDay).mockResolvedValue({
        status: 'success',
        message: 'Табель розблоковано',
    });
});

describe('ExportPanel', () => {
    it('offers the unlock only once the day is actually exported', async () => {
        renderPanel();

        await waitFor(() => {
            expect(directorApi.getDayExportState).toHaveBeenCalled();
        });
        expect(
            screen.queryByRole('button', { name: /Розблокувати табель/ }),
        ).not.toBeInTheDocument();
    });

    it('shows the unlock and the uploaded files for a frozen day', async () => {
        vi.mocked(directorApi.getDayExportState).mockResolvedValue(FROZEN);
        renderPanel();

        expect(
            await screen.findByRole('button', { name: /Розблокувати табель/ }),
        ).toBeInTheDocument();
        // Before this the only record of a day's files was a Telegram message.
        expect(screen.getByText('Основний звіт')).toBeInTheDocument();
        expect(
            screen.getByRole('link', { name: 'Глобальний_Звіт_2026-08-17.xlsx' }),
        ).toHaveAttribute('href', 'https://drive.example/report');
    });

    it('hides the whole block from anyone without manage_system', async () => {
        vi.mocked(directorApi.getDayExportState).mockResolvedValue(FROZEN);
        renderPanel(false);

        await waitFor(() => {
            expect(screen.getByText(/Звести Явку/)).toBeInTheDocument();
        });
        expect(
            screen.queryByRole('button', { name: /Розблокувати табель/ }),
        ).not.toBeInTheDocument();
        // The state is never even fetched: the query is gated with the button.
        expect(directorApi.getDayExportState).not.toHaveBeenCalled();
    });

    it('demands the typed date and a reason before it will unlock', async () => {
        vi.mocked(directorApi.getDayExportState).mockResolvedValue(FROZEN);
        const user = userEvent.setup();
        renderPanel();

        await user.click(await screen.findByRole('button', { name: /Розблокувати табель/ }));

        const proceed = screen.getByRole('button', { name: 'Продовжити' });
        expect(proceed).toBeDisabled();

        // The reason alone is not enough — the date is the second barrier, the
        // same one the final merge uses.
        await user.type(screen.getByLabelText(/Причина розблокування/), 'помилка в годинах');
        expect(proceed).toBeDisabled();

        const today = new Date();
        const iso = `${String(today.getFullYear())}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
        await user.type(screen.getByLabelText(new RegExp('введіть дату')), iso);
        expect(proceed).toBeEnabled();

        await user.click(proceed);
        await user.click(await screen.findByRole('button', { name: 'Розблокувати' }));

        await waitFor(() => {
            expect(directorApi.reopenExportedDay).toHaveBeenCalledWith(iso, 'помилка в годинах');
        });
    });

    it('offers a numbered correction once the day is waiting for one', async () => {
        vi.mocked(directorApi.getDayExportState).mockResolvedValue({
            ...FROZEN,
            is_exported: false,
            is_reopened: true,
            closed_shifts: 2,
        });
        renderPanel();

        // This is the «предлагать создать новый файл» the owner asked for: the
        // existing merge button renames itself rather than a new one appearing.
        expect(
            await screen.findByRole('button', { name: /Сформувати корекцію №2/ }),
        ).toBeInTheDocument();
        expect(screen.getByText(/Табель розблоковано для виправлення/)).toBeInTheDocument();
    });

    it('says what is missing when the correction has nothing to merge yet', async () => {
        vi.mocked(directorApi.getDayExportState).mockResolvedValue({
            ...FROZEN,
            is_exported: false,
            is_reopened: true,
            closed_shifts: 0,
        });
        renderPanel();

        expect(await screen.findByText(/бригадир здасть зміну заново/)).toBeInTheDocument();
    });
});
