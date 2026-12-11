import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import ImportPanel from './ImportPanel';
import { directorApi, type ImportReport } from '@/api/director.api';
import { ApiError } from '@/api/client';

vi.mock('@/api/director.api', () => ({
    directorApi: { importBatteries: vi.fn() },
}));

/**
 * One of each action, which is the whole point of the preview: a director has
 * to be able to see that row 5 is being created, row 6 changed, row 7 left
 * alone and row 8 skipped with a reason — before any of it happens.
 */
const REPORT: ImportReport = {
    sheet: 'Ассортимент',
    header_row: 2,
    columns: [
        { column: 'B', header: 'Артикул', field: 'name', label_uk: null, ignored_reason: null },
        {
            column: 'C',
            header: 'Наименование',
            field: 'display_name',
            label_uk: 'Найменування',
            ignored_reason: null,
        },
        {
            column: 'D',
            header: 'Коннектор',
            field: null,
            label_uk: null,
            ignored_reason: 'Комплектація — редагується в картці, а не у файлі',
        },
        { column: 'E', header: 'Пупирка', field: null, label_uk: null, ignored_reason: null },
    ],
    rows: [
        {
            row: 5,
            article: 'PRO-6S3P-21700-EVE50E-01',
            action: 'create',
            changes: [
                { field: 'norm', label_uk: 'Норма паяння', old: null, new: 8 },
                {
                    field: 'display_name',
                    label_uk: 'Найменування',
                    old: null,
                    new: 'Акумулятор 6S3P',
                },
            ],
            warnings: [],
            error: null,
        },
        {
            row: 6,
            article: 'PRO-4S2P-18650-SAM30Q-01',
            action: 'update',
            changes: [{ field: 'weight', label_uk: 'Вага', old: '1,95', new: '2,10' }],
            warnings: ['ємність 12000 мА·год не збігається з довідником (15000 = 5000 × 3)'],
            error: null,
        },
        {
            row: 7,
            article: 'PRO-2S4P-21700-EVE50E-01',
            action: 'skip',
            changes: [],
            warnings: [],
            error: null,
        },
        {
            row: 8,
            article: 'PRO-8S4P-21700-EVE50E-01',
            action: 'error',
            changes: [],
            warnings: [],
            error: 'вага без одиниці виміру — напишіть її в комірці, наприклад «1,95 кг»',
        },
    ],
    totals: { create: 1, update: 1, skip: 1, error: 1 },
    unknown_columns: ['Пупирка'],
    ignored_columns: [
        { header: 'Коннектор', reason: 'Комплектація — редагується в картці, а не у файлі' },
    ],
    unresolved_cells: ['NEWCEL'],
};

const NOTHING_TO_DO: ImportReport = {
    ...REPORT,
    rows: [REPORT.rows[2]!],
    totals: { create: 0, update: 0, skip: 1, error: 0 },
};

function aWorkbook(name = 'Ассортимент.xlsx'): File {
    return new File(['PK'], name, {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    });
}

function renderPanel({ canManage = true }: { canManage?: boolean } = {}) {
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
    return { queryClient, ...render(<ImportPanel canManage={canManage} />, { wrapper }) };
}

/** Pick the file the way a person does: through the hidden input. */
async function choose(user: ReturnType<typeof userEvent.setup>, file = aWorkbook()) {
    const input = screen.getByLabelText('Книга Excel із каталогом батарей');
    await user.upload(input, file);
    return input;
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.importBatteries).mockResolvedValue(REPORT);
});

describe('the catalogue import', () => {
    it('reads the chosen file as a preview and writes nothing', async () => {
        const user = userEvent.setup();
        renderPanel();
        await choose(user);

        await screen.findByText(/Прочитано з аркуша/);
        // The second argument is the whole safety of this screen.
        expect(directorApi.importBatteries).toHaveBeenCalledTimes(1);
        expect(directorApi.importBatteries).toHaveBeenCalledWith(expect.any(File), true);
    });

    it('shows every row with its action, its changes and its reason', async () => {
        const user = userEvent.setup();
        renderPanel();
        await choose(user);

        const created = within(
            (await screen.findByText('PRO-6S3P-21700-EVE50E-01')).closest('tr')!,
        );
        expect(created.getByText('Створити')).toBeInTheDocument();
        // Read off the whole line: «поле: старе → нове» is assembled from three
        // nodes, and a matcher over one of them would pass on a row that had
        // lost the arrow.
        expect(created.getAllByRole('listitem').map((line) => line.textContent)).toContain(
            'Найменування: порожньо → Акумулятор 6S3P',
        );

        const failed = within(screen.getByText('PRO-8S4P-21700-EVE50E-01').closest('tr')!);
        expect(failed.getByText('Помилка')).toBeInTheDocument();
        expect(failed.getByText(/вага без одиниці виміру/)).toBeInTheDocument();

        const updated = within(screen.getByText('PRO-4S2P-18650-SAM30Q-01').closest('tr')!);
        expect(updated.getByText(/ємність 12000/)).toBeInTheDocument();
    });

    it('names the columns it recognised and did not write, and the ones it did not know', async () => {
        const user = userEvent.setup();
        renderPanel();
        await choose(user);
        await screen.findByText(/Прочитано з аркуша/);

        await user.click(screen.getByText(/Колонки, які не записуються/));
        expect(
            screen.getByText(/Комплектація — редагується в картці, а не у файлі/),
        ).toBeInTheDocument();
        expect(screen.getByText(/Пупирка/)).toBeInTheDocument();
        // A cell the article names and the directory does not: the card is
        // still created, and the panel says what will be missing from it.
        expect(screen.getByText(/NEWCEL/)).toBeInTheDocument();
    });

    it('will not apply until the typed word is entered, and then sends the file again', async () => {
        const user = userEvent.setup();
        renderPanel();
        await choose(user);
        await screen.findByText(/Прочитано з аркуша/);

        await user.click(screen.getByRole('button', { name: 'Застосувати' }));
        // The dialog is up and nothing has been sent yet.
        expect(directorApi.importBatteries).toHaveBeenCalledTimes(1);

        await user.type(await screen.findByRole('textbox'), 'ЗАСТОСУВАТИ');
        const dialog = screen.getByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Застосувати' }));

        await waitFor(() =>
            expect(directorApi.importBatteries).toHaveBeenCalledWith(expect.any(File), false),
        );
    });

    it('refuses to offer «Застосувати» for a book that changes nothing', async () => {
        vi.mocked(directorApi.importBatteries).mockResolvedValue(NOTHING_TO_DO);
        const user = userEvent.setup();
        renderPanel();
        await choose(user);
        await screen.findByText(/Прочитано з аркуша/);

        expect(screen.getByRole('button', { name: 'Застосувати' })).toBeDisabled();
        expect(screen.getByText(/нічого не змінює/)).toBeInTheDocument();
    });

    it('shows the server’s own sentence when the file is refused', async () => {
        vi.mocked(directorApi.importBatteries).mockRejectedValue(
            new ApiError(422, {
                detail: 'Файл не є книгою Excel (.xlsx). Збережіть його як «Книга Excel (.xlsx)» — не .xls і не .csv',
            }),
        );
        const user = userEvent.setup();
        renderPanel();
        // Named .xlsx and not a workbook inside, which is the case that
        // actually reaches the server: the picker's `accept` already keeps a
        // file called .csv out, so a refusal can only ever be about content.
        await choose(user, aWorkbook('ціни.xlsx'));

        expect(await screen.findByText(/Збережіть його як «Книга Excel/)).toBeInTheDocument();
        // And no table under it: a refusal that left the previous preview on
        // screen would invite «Застосувати» for a file that was never read.
        expect(screen.queryByText(/Прочитано з аркуша/)).not.toBeInTheDocument();
    });

    it('shows the norm refusal as a refused file, with no table and no «Застосувати»', async () => {
        // «БХ-2c»: a file that writes a norm, from a keeper without the rules.
        vi.mocked(directorApi.importBatteries).mockRejectedValue(
            new ApiError(403, {
                detail: 'Норму виробітку задає лише той, хто має право «Ставки та правила оплати»: вона входить у розрахунок премії. Попросіть директора або керівника зміни.',
                code: 'workbook_refused',
            }),
        );
        const user = userEvent.setup();
        renderPanel();
        await choose(user, aWorkbook('каталог.xlsx'));

        expect(await screen.findByText(/Норму виробітку задає лише той/)).toBeInTheDocument();
        expect(screen.queryByText(/Прочитано з аркуша/)).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Застосувати/ })).not.toBeInTheDocument();
    });

    it('offers nobody without the right a way to import', () => {
        renderPanel({ canManage: false });
        expect(screen.queryByRole('button', { name: 'Вибрати книгу' })).not.toBeInTheDocument();
        expect(screen.getByText(/Керування системою/)).toBeInTheDocument();
    });
});
