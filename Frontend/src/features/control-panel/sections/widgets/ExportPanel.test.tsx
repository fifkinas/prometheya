/**
 * «Зведення та вивантаження»: the download line, and the correction path.
 *
 * An exported day used to be a dead end: the panel said nothing about what had
 * already gone to Drive, and the only way out of the freeze was an UPDATE typed
 * into the database. These tests pin what the panel offers instead — the
 * unlock, the history, and the button changing its mind once a correction is
 * pending.
 *
 * Since 21.08.2026 all of that lives behind «Закриття дня», because the thing
 * a director actually does here — pull today's merge — was four buttons under
 * three blocks of month-closing machinery.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import ExportPanel from './ExportPanel';
import { ApiError } from '@/api/client';
import { directorApi, type DayExportState } from '@/api/director.api';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getDayExportState: vi.fn(),
        reopenExportedDay: vi.fn(),
        runDailyExport: vi.fn(),
        resetDayAttendance: vi.fn(),
        downloadAttendanceMerge: vi.fn(),
        downloadOutputMerge: vi.fn(),
        downloadDayBook: vi.fn(),
        downloadAttendanceByEmployment: vi.fn(),
        downloadDayBookByEmployment: vi.fn(),
        getExportSettings: vi.fn(),
        saveExportSettings: vi.fn(),
    },
}));

/** Every day on, nothing skipped — what the plant ships with (batch «Д9»). */
const EVERY_DAY = {
    days: {
        upload_mon: true,
        upload_tue: true,
        upload_wed: true,
        upload_thu: true,
        upload_fri: true,
        upload_sat: true,
        upload_sun: true,
    },
    skip_upload_date: null,
    skip_upload_until: null,
    today: '2026-08-17',
};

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
            triggered_by_name: null,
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

const todayISO = () => {
    const today = new Date();
    return `${String(today.getFullYear())}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
};

/** Everything irreversible is one click in. */
async function openClosing(user: ReturnType<typeof userEvent.setup>) {
    await user.click(await screen.findByRole('button', { name: /Закриття дня/ }));
}

/** The real toast and the real confirm take part: the guards ARE the wiring. */
function makeWrapper() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
}

function renderPanel(canRunFinalMerge = true, canExportSalary = false) {
    return render(
        <ExportPanel
            liveShifts={[]}
            canRunFinalMerge={canRunFinalMerge}
            canExportSalary={canExportSalary}
        />,
        { wrapper: makeWrapper() },
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getDayExportState).mockResolvedValue(CLEAN);
    vi.mocked(directorApi.reopenExportedDay).mockResolvedValue({
        status: 'success',
        message: 'Табель розблоковано',
    });
    vi.mocked(directorApi.downloadAttendanceMerge).mockResolvedValue(undefined);
    vi.mocked(directorApi.downloadOutputMerge).mockResolvedValue(undefined);
    vi.mocked(directorApi.runDailyExport).mockResolvedValue({
        status: 'success',
        message: 'Фінальне зведення виконано',
    });
    vi.mocked(directorApi.resetDayAttendance).mockResolvedValue({
        status: 'success',
        message: 'Явку скинуто всім за день',
    });
    vi.mocked(directorApi.getExportSettings).mockResolvedValue(EVERY_DAY);
    vi.mocked(directorApi.saveExportSettings).mockResolvedValue(EVERY_DAY);
});

describe('ExportPanel download line', () => {
    it('pulls the attendance merge without drafts by default', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(screen.getByRole('button', { name: 'Завантажити' }));

        await waitFor(() => {
            expect(directorApi.downloadAttendanceMerge).toHaveBeenCalledWith(todayISO(), 'final');
        });
        expect(directorApi.downloadOutputMerge).not.toHaveBeenCalled();
    });

    it('pulls the output preview once both switches are moved', async () => {
        // The four buttons this replaced spelled the combination out; the two
        // controls carry the same two decisions between them.
        const user = userEvent.setup();
        renderPanel();

        await user.click(screen.getByRole('button', { name: 'Виробіток' }));
        await user.click(screen.getByRole('switch', { name: /З чернетками/ }));
        await user.click(screen.getByRole('button', { name: 'Завантажити' }));

        await waitFor(() => {
            expect(directorApi.downloadOutputMerge).toHaveBeenCalledWith(todayISO(), 'preview');
        });
        expect(directorApi.downloadAttendanceMerge).not.toHaveBeenCalled();
    });

    it('says which of the two kinds is selected', async () => {
        const user = userEvent.setup();
        renderPanel();

        expect(screen.getByRole('button', { name: 'Явка' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );

        await user.click(screen.getByRole('button', { name: 'Виробіток' }));

        expect(screen.getByRole('button', { name: 'Явка' })).toHaveAttribute(
            'aria-pressed',
            'false',
        );
        expect(screen.getByRole('button', { name: 'Виробіток' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
    });
});

describe('ExportPanel closing block', () => {
    it('keeps the irreversible half folded away until it is asked for', async () => {
        const user = userEvent.setup();
        renderPanel();

        expect(
            screen.queryByRole('button', { name: /Фінальне зведення дня/ }),
        ).not.toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: /Скинути явку всім за день/ }),
        ).not.toBeInTheDocument();

        await openClosing(user);

        expect(screen.getByRole('button', { name: /Фінальне зведення дня/ })).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: /Скинути явку всім за день/ }),
        ).toBeInTheDocument();
    });

    it('offers the unlock only once the day is actually exported', async () => {
        const user = userEvent.setup();
        renderPanel();

        await waitFor(() => {
            expect(directorApi.getDayExportState).toHaveBeenCalled();
        });
        await openClosing(user);

        expect(
            screen.queryByRole('button', { name: /Розблокувати табель/ }),
        ).not.toBeInTheDocument();
    });

    it('shows the unlock and the uploaded files for a frozen day', async () => {
        vi.mocked(directorApi.getDayExportState).mockResolvedValue(FROZEN);
        const user = userEvent.setup();
        renderPanel();
        await openClosing(user);

        expect(screen.getByRole('button', { name: /Розблокувати табель/ })).toBeInTheDocument();
        // Before this the only record of a day's files was a Telegram message.
        expect(screen.getByText('Основний звіт')).toBeInTheDocument();
        expect(
            screen.getByRole('link', { name: 'Глобальний_Звіт_2026-08-17.xlsx' }),
        ).toHaveAttribute('href', 'https://drive.example/report');
    });

    it('hides the whole block from anyone without manage_system', async () => {
        vi.mocked(directorApi.getDayExportState).mockResolvedValue(FROZEN);
        renderPanel(false);

        // The download line stays: pulling a merge is not closing a day.
        await waitFor(() => {
            expect(screen.getByRole('button', { name: 'Завантажити' })).toBeInTheDocument();
        });
        expect(screen.queryByRole('button', { name: /Закриття дня/ })).not.toBeInTheDocument();
        // The state is never even fetched: the query is gated with the button.
        expect(directorApi.getDayExportState).not.toHaveBeenCalled();
    });

    it('carries the Drive schedule inside the fold, and asks for it only there', async () => {
        // Batch «Д9». The question «чи вивантажуємо сьогодні» is asked while
        // looking at the day, so it lives beside the buttons that close one —
        // and it costs nothing until somebody opens the fold.
        const user = userEvent.setup();
        renderPanel();

        expect(directorApi.getExportSettings).not.toHaveBeenCalled();

        await openClosing(user);

        expect(await screen.findByRole('switch', { name: 'Нд' })).toBeChecked();
        expect(screen.getByRole('button', { name: 'Пропустити сьогодні' })).toBeInTheDocument();
    });

    it('demands the typed date and a reason before it will unlock', async () => {
        vi.mocked(directorApi.getDayExportState).mockResolvedValue(FROZEN);
        const user = userEvent.setup();
        renderPanel();
        await openClosing(user);

        await user.click(screen.getByRole('button', { name: /Розблокувати табель/ }));

        const proceed = screen.getByRole('button', { name: 'Продовжити' });
        expect(proceed).toBeDisabled();

        // The reason alone is not enough — the date is the second barrier, the
        // same one the final merge uses.
        await user.type(screen.getByLabelText(/Причина розблокування/), 'помилка в годинах');
        expect(proceed).toBeDisabled();

        const iso = todayISO();
        await user.type(screen.getByLabelText(new RegExp('введіть дату')), iso);
        expect(proceed).toBeEnabled();

        await user.click(proceed);
        await user.click(await screen.findByRole('button', { name: 'Розблокувати' }));

        await waitFor(() => {
            expect(directorApi.reopenExportedDay).toHaveBeenCalledWith(iso, 'помилка в годинах');
        });
    });

    it('says on the fold whether, when and by whom the day was merged («Р-23»)', async () => {
        const user = userEvent.setup();
        const { unmount } = renderPanel();
        expect(await screen.findByText('Не зведено')).toBeInTheDocument();
        unmount();

        vi.mocked(directorApi.getDayExportState).mockResolvedValue(FROZEN);
        const second = renderPanel();
        expect(await screen.findByText('Зведено 17.08 о 17:40, автоматично')).toBeInTheDocument();
        second.unmount();

        vi.mocked(directorApi.getDayExportState).mockResolvedValue({
            ...FROZEN,
            last_revision: 2,
            next_revision: 3,
            exports: [
                {
                    revision: 2,
                    file_name: 'Глобальний_Звіт_2026-08-17_Корекція_2.xlsx',
                    drive_link: 'https://drive.example/correction',
                    worklog_file_name: null,
                    worklog_link: null,
                    created_at: '2026-08-18T09:05:00+03:00',
                    triggered_by_name: 'Шпак Жанна Іванівна',
                },
                ...FROZEN.exports,
            ],
        });
        renderPanel();
        expect(
            await screen.findByText('Зведено 18.08 о 09:05, Шпак Ж. І., корекція №2'),
        ).toBeInTheDocument();

        // And each file under the fold carries its own author.
        await openClosing(user);
        expect(screen.getByText('Шпак Жанна Іванівна')).toBeInTheDocument();
        expect(screen.getByText('автоматично')).toBeInTheDocument();
    });

    it('says in the unlock what comes after it («Р-23»)', async () => {
        vi.mocked(directorApi.getDayExportState).mockResolvedValue(FROZEN);
        const user = userEvent.setup();
        renderPanel();
        await openClosing(user);

        await user.click(screen.getByRole('button', { name: /Розблокувати табель/ }));

        expect(
            screen.getByText(/Потім сформуйте корекцію №2 — інакше автоекспорт цю дату/),
        ).toBeInTheDocument();
    });

    it('offers a numbered correction once the day is waiting for one', async () => {
        vi.mocked(directorApi.getDayExportState).mockResolvedValue({
            ...FROZEN,
            is_exported: false,
            is_reopened: true,
            closed_shifts: 2,
        });
        const user = userEvent.setup();
        renderPanel();

        // The warning stays outside the fold: a reopened day moves on its own
        // for nobody, so folding it away would be how it gets forgotten.
        expect(await screen.findByText(/Табель розблоковано для виправлення/)).toBeInTheDocument();

        await openClosing(user);

        // This is the «предлагать создать новый файл» the owner asked for: the
        // existing merge button renames itself rather than a new one appearing.
        expect(screen.getByRole('button', { name: /Сформувати корекцію №2/ })).toBeInTheDocument();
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

/**
 * The final merge and the day reset: the two things on this screen that cannot
 * be taken back, and the two that had no test at all.
 *
 * The merge flips every closed shift to «вивантажено», puts the files on
 * Google Drive and makes the 17:40 export skip the date; the reset erases every
 * attendance mark every foreman made that day. Each is guarded three deep —
 * button, typed date, dialog — and every one of those barriers is only worth
 * what a test says it is.
 */
describe('ExportPanel final merge', () => {
    it('will not run until the date is typed out in full', async () => {
        const user = userEvent.setup();
        renderPanel();
        await openClosing(user);

        await user.click(screen.getByRole('button', { name: /Фінальне зведення дня/ }));

        const proceed = screen.getByRole('button', { name: 'Продовжити' });
        expect(proceed).toBeDisabled();

        // Nearly right is wrong: this is the barrier against a director who is
        // on the button out of habit.
        await user.type(screen.getByLabelText(/введіть дату зведення/), '2026-01-01');
        expect(proceed).toBeDisabled();
    });

    it('goes to Drive only after the typed date and the dialog', async () => {
        const user = userEvent.setup();
        renderPanel();
        await openClosing(user);

        await user.click(screen.getByRole('button', { name: /Фінальне зведення дня/ }));
        const iso = todayISO();
        await user.type(screen.getByLabelText(/введіть дату зведення/), iso);
        await user.click(screen.getByRole('button', { name: 'Продовжити' }));

        await user.click(await screen.findByRole('button', { name: 'Виконати зведення' }));

        await waitFor(() => expect(directorApi.runDailyExport).toHaveBeenCalledWith(iso));
        expect(await screen.findByText('Фінальне зведення виконано')).toBeInTheDocument();
    });

    it('sends nothing when the dialog is answered «no»', async () => {
        const user = userEvent.setup();
        renderPanel();
        await openClosing(user);

        await user.click(screen.getByRole('button', { name: /Фінальне зведення дня/ }));
        await user.type(screen.getByLabelText(/введіть дату зведення/), todayISO());
        await user.click(screen.getByRole('button', { name: 'Продовжити' }));
        await user.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(directorApi.runDailyExport).not.toHaveBeenCalled();
    });

    it('names the foremen whose reports will be left out', async () => {
        // The whole point of the pause: a merge run at 15:00 leaves out
        // everybody still typing, and their day does not reach payroll.
        const user = userEvent.setup();
        render(
            <ExportPanel
                liveShifts={[
                    {
                        foreman_id: 1,
                        foreman_name: 'Коваленко Сергій Петрович',
                        shift_id: 5,
                        status: 'draft',
                        submitted_at: '-',
                        last_activity: '14:20',
                    },
                ]}
                canRunFinalMerge
            />,
            { wrapper: makeWrapper() },
        );
        await openClosing(user);

        await user.click(screen.getByRole('button', { name: /Фінальне зведення дня/ }));

        expect(screen.getByText(/Ще в процесі/)).toBeInTheDocument();
        expect(screen.getByText(/Коваленко/)).toBeInTheDocument();
    });

    it('says plainly when there is nothing left in draft', async () => {
        const user = userEvent.setup();
        renderPanel();
        await openClosing(user);

        await user.click(screen.getByRole('button', { name: /Фінальне зведення дня/ }));

        expect(screen.getByText('Всі бригадири здали звіти — чернеток немає.')).toBeInTheDocument();
    });

    it('does not report a merge the server refused', async () => {
        vi.mocked(directorApi.runDailyExport).mockRejectedValue(new Error('Немає закритих змін'));
        const user = userEvent.setup();
        renderPanel();
        await openClosing(user);

        await user.click(screen.getByRole('button', { name: /Фінальне зведення дня/ }));
        await user.type(screen.getByLabelText(/введіть дату зведення/), todayISO());
        await user.click(screen.getByRole('button', { name: 'Продовжити' }));
        await user.click(await screen.findByRole('button', { name: 'Виконати зведення' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Немає закритих змін');
    });
});

describe('ExportPanel day reset', () => {
    it('erases the day only after the typed date and the dialog', async () => {
        const user = userEvent.setup();
        renderPanel();
        await openClosing(user);

        await user.click(screen.getByRole('button', { name: /Скинути явку всім за день/ }));
        const proceed = screen.getByRole('button', { name: 'Продовжити' });
        expect(proceed).toBeDisabled();

        const iso = todayISO();
        await user.type(screen.getByLabelText(/введіть дату/), iso);
        await user.click(proceed);
        await user.click(await screen.findByRole('button', { name: 'Скинути явку' }));

        await waitFor(() => expect(directorApi.resetDayAttendance).toHaveBeenCalledWith(iso));
    });

    it('erases nothing when the dialog is answered «no»', async () => {
        const user = userEvent.setup();
        renderPanel();
        await openClosing(user);

        await user.click(screen.getByRole('button', { name: /Скинути явку всім за день/ }));
        await user.type(screen.getByLabelText(/введіть дату/), todayISO());
        await user.click(screen.getByRole('button', { name: 'Продовжити' }));
        await user.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(directorApi.resetDayAttendance).not.toHaveBeenCalled();
    });
});

describe('ExportPanel download', () => {
    it('says why when the file does not come', async () => {
        vi.mocked(directorApi.downloadAttendanceMerge).mockRejectedValue(
            new Error('Немає даних за цю дату'),
        );
        const user = userEvent.setup();
        renderPanel();

        await user.click(screen.getByRole('button', { name: /Завантажити/ }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Немає даних за цю дату');
    });
});

/**
 * «Ж-6»: «Явка і виробіток» over a period — the one-day merge of handed-in
 * statements looped over the days, at most 92 of them. A read, so there is
 * nothing to confirm; a refusal is said under the button in the server's words.
 */
describe('ExportPanel period day-book', () => {
    it('downloads the two sheets for the dates typed', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.downloadDayBook).mockResolvedValue(undefined);
        renderPanel();

        fireEvent.change(screen.getByLabelText('Від'), { target: { value: '2026-07-01' } });
        fireEvent.change(screen.getByLabelText('До'), { target: { value: '2026-09-30' } });
        await user.click(screen.getByRole('button', { name: 'Явка і виробіток за період' }));

        await waitFor(() =>
            expect(directorApi.downloadDayBook).toHaveBeenCalledWith('2026-07-01', '2026-09-30'),
        );
        expect(screen.getByText(/^До 92 днів/)).toBeInTheDocument();
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('says a period past 92 days under the button, in the server\u2019s words', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.downloadDayBook).mockRejectedValue(
            new ApiError(413, {
                detail: 'Період не більше 92 днів — оберіть коротший проміжок або вивантажте кілька файлів',
            }),
        );
        renderPanel();

        await user.click(screen.getByRole('button', { name: 'Явка і виробіток за період' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Період не більше 92 днів — оберіть коротший проміжок або вивантажте кілька файлів',
        );
    });
});

/**
 * «Ж-9»: «Явка» by «Оформлення». Four toggles in each row, drawn only for an
 * `export_salary` holder; none ticked is the plain file by the plain route,
 * any ticked is one list (or one combined list) by the new route.
 */
describe('ExportPanel employment toggles', () => {
    it('draws no toggles for a reader without export_salary', async () => {
        renderPanel(true, false);

        await screen.findByRole('button', { name: 'Завантажити' });
        expect(screen.queryByRole('group', { name: 'Оформлення за день' })).not.toBeInTheDocument();
        expect(
            screen.queryByRole('group', { name: 'Оформлення за період' }),
        ).not.toBeInTheDocument();
    });

    it('keeps the plain file while nothing is ticked', async () => {
        const user = userEvent.setup();
        renderPanel(true, true);

        await user.click(screen.getByRole('button', { name: 'Завантажити' }));

        await waitFor(() =>
            expect(directorApi.downloadAttendanceMerge).toHaveBeenCalledWith(todayISO(), 'final'),
        );
        expect(directorApi.downloadAttendanceByEmployment).not.toHaveBeenCalled();
        expect(screen.queryByText(/^У файлі лише ті/)).not.toBeInTheDocument();
    });

    it('sends the ticked lists and says what the file holds', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.downloadAttendanceByEmployment).mockResolvedValue(undefined);
        renderPanel(true, true);
        const day = screen.getByRole('group', { name: 'Оформлення за день' });

        await user.click(within(day).getByRole('button', { name: 'Стажери' }));
        await user.click(within(day).getByRole('button', { name: 'Офіційні' }));
        await user.click(screen.getByRole('button', { name: 'Завантажити' }));

        expect(within(day).getByRole('button', { name: 'Офіційні' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        expect(within(day).getByRole('button', { name: 'Неофіційні' })).toHaveAttribute(
            'aria-pressed',
            'false',
        );
        await waitFor(() =>
            expect(directorApi.downloadAttendanceByEmployment).toHaveBeenCalledWith(
                todayISO(),
                'final',
                ['trainee', 'official'],
            ),
        );
        expect(directorApi.downloadAttendanceMerge).not.toHaveBeenCalled();
        expect(screen.getByText(/^У файлі лише ті, хто того дня/)).toBeInTheDocument();
    });

    it('hides the toggles for «Виробіток», which has no such column', async () => {
        const user = userEvent.setup();
        renderPanel(true, true);
        await user.click(
            within(screen.getByRole('group', { name: 'Оформлення за день' })).getByRole('button', {
                name: 'Офіційні',
            }),
        );

        await user.click(screen.getByRole('button', { name: 'Виробіток' }));
        await user.click(screen.getByRole('button', { name: 'Завантажити' }));

        expect(screen.queryByRole('group', { name: 'Оформлення за день' })).not.toBeInTheDocument();
        await waitFor(() =>
            expect(directorApi.downloadOutputMerge).toHaveBeenCalledWith(todayISO(), 'final'),
        );
    });

    it('names the period file on its button and says a refusal in the server’s words', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.downloadDayBookByEmployment).mockRejectedValue(
            new ApiError(404, {
                detail: 'З 01.07.2026 по 30.09.2026 у явці немає людей з оформленням «Офіційно» чи «Стажер» — оберіть інше оформлення або дату',
            }),
        );
        renderPanel(true, true);
        const period = screen.getByRole('group', { name: 'Оформлення за період' });
        fireEvent.change(screen.getByLabelText('Від'), { target: { value: '2026-07-01' } });
        fireEvent.change(screen.getByLabelText('До'), { target: { value: '2026-09-30' } });

        await user.click(within(period).getByRole('button', { name: 'Офіційні' }));
        await user.click(within(period).getByRole('button', { name: 'Стажери' }));
        await user.click(
            screen.getByRole('button', { name: 'Явка за період: офіційні + стажери' }),
        );

        expect(directorApi.downloadDayBookByEmployment).toHaveBeenCalledWith(
            '2026-07-01',
            '2026-09-30',
            ['official', 'trainee'],
        );
        expect(directorApi.downloadDayBook).not.toHaveBeenCalled();
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'у явці немає людей з оформленням «Офіційно» чи «Стажер»',
        );
    });
});
