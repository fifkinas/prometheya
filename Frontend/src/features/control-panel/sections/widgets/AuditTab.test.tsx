import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import AuditTab from './AuditTab';
import { ApiError } from '@/api/client';
import { directorApi, type ActionLog } from '@/api/director.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { todayKyivISO } from '@/lib/date';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getActionLogs: vi.fn(),
        getActionLogsForPeriod: vi.fn(),
        downloadActionLogs: vi.fn(),
    },
}));

/**
 * The journal used to be fifty rows with no way to look inside them. Four tabs
 * and one search box are what the owner asked for (21.08.2026), and both run
 * in the browser over the five hundred rows the server sends.
 */

let nextId = 1;
const log = (over: Partial<ActionLog> = {}): ActionLog => ({
    id: nextId++,
    admin: 'Директор Дмитро',
    action: 'Явка',
    desc: 'Відмітив зміну',
    time: '21.08 14:31',
    at: '2026-08-21T14:31:00+03:00',
    ...over,
});

/** `count` lines, described «Дія 1» … «Дія n», in the order the server sends. */
const manyLogs = (count: number, over: Partial<ActionLog> = {}) =>
    Array.from({ length: count }, (_, i) => log({ desc: `Дія ${i + 1}`, ...over }));

function renderTab(canManageAccesses = false) {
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
    return render(<AuditTab canManageAccesses={canManageAccesses} />, { wrapper });
}

/** A filter chip of the journal's one list, by its label («Р-27d» 3d-4). */
const chip = (label: string) => screen.getByRole('button', { name: new RegExp(`^${label}`) });

describe('AuditTab', () => {
    beforeEach(() => {
        nextId = 1;
        vi.clearAllMocks();
    });

    it('draws the four groups as filter chips of one list, never a third row of tabs', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([
            log({ action: 'Реєстрація', desc: 'Додано працівника' }),
        ]);

        renderTab();
        await waitFor(() => expect(screen.getByText('Додано працівника')).toBeInTheDocument());

        expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
        const group = screen.getByRole('group', { name: 'Які дії показати' });
        expect(
            within(group)
                .getAllByRole('button')
                .map((button) => button.textContent),
        ).toEqual(['Усі1', 'Люди1', 'Явка0', 'Виробництво0']);
        expect(chip('Усі')).toHaveAttribute('aria-pressed', 'true');
    });

    it('keeps a tab to the kinds of action that belong in it', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([
            log({ action: 'Реєстрація', desc: 'Додано працівника' }),
            log({ action: 'Явка', desc: 'Відмітив зміну' }),
            log({ action: 'Якість', desc: 'Списав брак' }),
        ]);

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Додано працівника')).toBeInTheDocument());

        await user.click(chip('Люди'));

        expect(screen.getByText('Додано працівника')).toBeInTheDocument();
        expect(screen.queryByText('Відмітив зміну')).not.toBeInTheDocument();
        expect(screen.queryByText('Списав брак')).not.toBeInTheDocument();
    });

    it('files the personnel board under «Люди»', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([
            log({ action: 'Розподіл', desc: 'Змінив дошку розподілу персоналу: 3 людей' }),
            log({ action: 'Якість', desc: 'Списав брак' }),
        ]);

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Списав брак')).toBeInTheDocument());

        await user.click(chip('Люди'));

        expect(screen.getByText('Змінив дошку розподілу персоналу: 3 людей')).toBeInTheDocument();
        expect(screen.queryByText('Списав брак')).not.toBeInTheDocument();
    });

    it('files «Доступи» under «Люди» only for manage_accesses («И-5b»)', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([
            log({ action: 'Доступи', desc: 'Додано доступ «Пошта складу»' }),
            log({ action: 'Реєстрація', desc: 'Додано працівника' }),
        ]);

        const user = userEvent.setup();
        renderTab(false);
        await waitFor(() => expect(screen.getByText('Додано працівника')).toBeInTheDocument());
        await user.click(chip('Люди'));

        expect(screen.getByText('Додано працівника')).toBeInTheDocument();
        expect(screen.queryByText('Додано доступ «Пошта складу»')).not.toBeInTheDocument();
    });

    it('a manage_accesses reader finds «Доступи» under «Люди»', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([
            log({ action: 'Доступи', desc: 'Додано доступ «Пошта складу»' }),
            log({ action: 'Якість', desc: 'Списав брак' }),
        ]);

        const user = userEvent.setup();
        renderTab(true);
        await waitFor(() => expect(screen.getByText('Списав брак')).toBeInTheDocument());
        await user.click(chip('Люди'));

        expect(screen.getByText('Додано доступ «Пошта складу»')).toBeInTheDocument();
        expect(screen.queryByText('Списав брак')).not.toBeInTheDocument();
    });

    it('finds a line by the name of whoever did it', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([
            log({ admin: 'Петренко Іван', desc: 'Перша дія' }),
            log({ admin: 'Коваленко Марія', desc: 'Друга дія' }),
        ]);

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Перша дія')).toBeInTheDocument());

        await user.type(screen.getByLabelText('Пошук'), 'Коваленко');

        expect(screen.getByText('Друга дія')).toBeInTheDocument();
        expect(screen.queryByText('Перша дія')).not.toBeInTheDocument();
    });

    it('finds a line by the time on it', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([
            log({ time: '21.08 14:31', desc: 'По обіді' }),
            log({ time: '21.08 08:02', desc: 'Зранку' }),
        ]);

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Зранку')).toBeInTheDocument());

        await user.type(screen.getByLabelText('Пошук'), '08:02');

        expect(screen.getByText('Зранку')).toBeInTheDocument();
        expect(screen.queryByText('По обіді')).not.toBeInTheDocument();
    });

    it('finds a line by a date the row never displays', async () => {
        // «21.08 14:31» has no year in it. The ISO stamp beside it does, which
        // is the whole reason the server sends both.
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([
            log({ at: '2026-07-04T09:00:00+03:00', time: '04.07 09:00', desc: 'Липнева дія' }),
            log({ at: '2026-08-21T14:31:00+03:00', time: '21.08 14:31', desc: 'Серпнева дія' }),
        ]);

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Липнева дія')).toBeInTheDocument());

        await user.type(screen.getByLabelText('Пошук'), '2026-07');

        expect(screen.getByText('Липнева дія')).toBeInTheDocument();
        expect(screen.queryByText('Серпнева дія')).not.toBeInTheDocument();
    });

    it('keeps an unmapped kind of action visible under «Усі»', async () => {
        // A new action_type nobody added to a tab list must not disappear —
        // the journal is the one screen where a silent omission is the bug.
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([
            log({ action: 'Новий-Тип', desc: 'Щось нове' }),
        ]);

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Щось нове')).toBeInTheDocument());

        await user.click(chip('Люди'));
        expect(screen.queryByText('Щось нове')).not.toBeInTheDocument();

        await user.click(chip('Усі'));
        expect(screen.getByText('Щось нове')).toBeInTheDocument();
    });

    it('says nothing was found rather than pretending the journal is empty', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([log({ desc: 'Єдина дія' })]);

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Єдина дія')).toBeInTheDocument());

        await user.type(screen.getByLabelText('Пошук'), 'не-існує');

        expect(screen.getByText('Нічого не знайдено')).toBeInTheDocument();
    });

    it('draws the tab count as an element of its own, not welded to the label', async () => {
        // `getByText` matches an element whose own text is exactly «3». As two
        // bare children of one flex button the count had no element to be in,
        // the button read «Усі3», and `gap-2` had nothing to sit between —
        // which is how the shop floor got «Усі139» (owner, 21.08.2026).
        vi.mocked(directorApi.getActionLogs).mockResolvedValue(manyLogs(3));

        renderTab();
        await waitFor(() => expect(screen.getByText('Дія 1')).toBeInTheDocument());

        expect(within(chip('Усі')).getByText('3')).toBeInTheDocument();
    });

    it('puts the second twenty on page two', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue(manyLogs(45));

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Дія 1')).toBeInTheDocument());
        expect(screen.queryByText('Дія 21')).not.toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Сторінка 2' }));

        expect(screen.getByText('Дія 21')).toBeInTheDocument();
        expect(screen.getByText('Дія 40')).toBeInTheDocument();
        expect(screen.queryByText('Дія 20')).not.toBeInTheDocument();
        expect(screen.queryByText('Дія 41')).not.toBeInTheDocument();
        expect(screen.getByText('Показано 21–40 з 45')).toBeInTheDocument();
    });

    it('offers no way back from the first page, and no way on from the last', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue(manyLogs(45));

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Дія 1')).toBeInTheDocument());

        expect(screen.getByRole('button', { name: 'Попередня сторінка' })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Наступна сторінка' })).toBeEnabled();

        await user.click(screen.getByRole('button', { name: 'Сторінка 3' }));

        expect(screen.getByRole('button', { name: 'Попередня сторінка' })).toBeEnabled();
        expect(screen.getByRole('button', { name: 'Наступна сторінка' })).toBeDisabled();
    });

    it('hides the pages entirely when there is only one of them', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue(manyLogs(5));

        renderTab();
        await waitFor(() => expect(screen.getByText('Дія 1')).toBeInTheDocument());

        expect(screen.queryByRole('navigation', { name: 'Сторінки' })).not.toBeInTheDocument();
        expect(screen.queryByText(/Показано/)).not.toBeInTheDocument();
    });

    it('goes back to the first page when the tab changes', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([
            ...manyLogs(30, { action: 'Явка' }),
            ...manyLogs(30, { action: 'Реєстрація' }),
        ]);

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Дія 1')).toBeInTheDocument());

        await user.click(screen.getByRole('button', { name: 'Сторінка 3' }));
        expect(screen.getByRole('button', { name: 'Сторінка 3' })).toHaveAttribute(
            'aria-current',
            'page',
        );

        await user.click(chip('Люди'));

        // Page three of «Усі» is nowhere near page three of a tab holding half
        // as much, and landing on an empty page reads as an empty journal.
        expect(screen.getByRole('button', { name: 'Сторінка 1' })).toHaveAttribute(
            'aria-current',
            'page',
        );
    });

    it('goes back to the first page when the search changes', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue(manyLogs(45));

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Дія 1')).toBeInTheDocument());

        await user.click(screen.getByRole('button', { name: 'Сторінка 2' }));
        await user.type(screen.getByLabelText('Пошук'), 'Директор');

        expect(screen.getByRole('button', { name: 'Сторінка 1' })).toHaveAttribute(
            'aria-current',
            'page',
        );
        expect(screen.getByText('Дія 1')).toBeInTheDocument();
    });

    it('counts what the search found beside what the journal holds', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([
            log({ admin: 'Петренко Іван', desc: 'Перша дія' }),
            log({ admin: 'Коваленко Марія', desc: 'Друга дія' }),
            log({ admin: 'Коваленко Марія', desc: 'Третя дія' }),
        ]);

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Перша дія')).toBeInTheDocument());
        expect(screen.getByRole('heading', { name: /Журнал дій/ })).toHaveTextContent('3');

        await user.type(screen.getByLabelText('Пошук'), 'Коваленко');

        expect(screen.getByRole('heading', { name: /Журнал дій/ })).toHaveTextContent('2 з 3');
    });

    it('stays on the tab the reader chose when the search box is cleared', async () => {
        // The other half of the owner's screenshot (27.08.2026): the pill slid
        // off, and the question underneath it was whether the tab itself had
        // moved. It must not — the search narrows what a tab holds, it does not
        // choose the tab.
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([
            log({ action: 'Реєстрація', desc: 'Додано працівника' }),
            log({ action: 'Явка', desc: 'Відмітив зміну' }),
        ]);

        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Додано працівника')).toBeInTheDocument());
        await user.click(chip('Люди'));

        await user.type(screen.getByLabelText('Пошук'), 'Додано');
        await user.clear(screen.getByLabelText('Пошук'));

        expect(chip('Люди')).toHaveAttribute('aria-pressed', 'true');
        expect(chip('Усі')).toHaveAttribute('aria-pressed', 'false');
        expect(screen.queryByText('Відмітив зміну')).not.toBeInTheDocument();
    });

    it('draws no bin on any row, for anybody', async () => {
        // «Р-9», owner 20.09.2026: no line leaves the journal. The route, the
        // service function and the button went together; a `delete_action_logs`
        // holder sees the same read-only list as everybody else.
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([log({ desc: 'Єдина дія' })]);

        renderTab();
        await waitFor(() => expect(screen.getByText('Єдина дія')).toBeInTheDocument());

        expect(screen.queryByRole('button', { name: /Видалити/ })).not.toBeInTheDocument();
    });
});

/**
 * «Ж-7» (23.10.2026): the owner asked to pick the days the journal shows and
 * to take them away as Excel. The list without a period is the journal as it
 * always opened; a period is applied by «Застосувати», counted by the server,
 * and downloaded by «Excel за період» — a read, so a refusal is said under the
 * button and nothing claims it worked.
 */
describe('AuditTab — a period and its workbook', () => {
    beforeEach(() => {
        nextId = 1;
        vi.clearAllMocks();
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([log({ desc: 'Найновіша дія' })]);
    });

    const setDates = (from: string, to: string) => {
        fireEvent.change(screen.getByLabelText('Період від'), { target: { value: from } });
        fireEvent.change(screen.getByLabelText('Період до'), { target: { value: to } });
    };

    it('keeps «Excel за період» disabled and says why until a period is applied', async () => {
        vi.mocked(directorApi.getActionLogsForPeriod).mockResolvedValue({
            rows: [log({ desc: 'Дія періоду' })],
            total: 1,
            firstAt: '2026-08-01T09:00:00+03:00',
        });
        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Найновіша дія')).toBeInTheDocument());

        const excel = screen.getByRole('button', { name: /Excel за період/ });
        expect(excel).toBeDisabled();
        expect(screen.getByText('Оберіть період')).toBeInTheDocument();

        fireEvent.change(screen.getByLabelText('Період від'), { target: { value: '2026-10-01' } });
        expect(excel).toBeDisabled();
        expect(screen.getByText('Оберіть період')).toBeInTheDocument();

        // Both days typed but not applied: the list still shows the newest
        // lines, so the file would not be what the screen shows.
        fireEvent.change(screen.getByLabelText('Період до'), { target: { value: '2026-10-20' } });
        expect(excel).toBeDisabled();
        expect(screen.getByText('Натисніть «Застосувати»')).toBeInTheDocument();
        expect(screen.queryByText('Оберіть період')).not.toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Застосувати' }));
        await waitFor(() => expect(excel).toBeEnabled());
        expect(screen.queryByText('Натисніть «Застосувати»')).not.toBeInTheDocument();

        fireEvent.change(screen.getByLabelText('Період до'), { target: { value: '2026-10-21' } });
        expect(excel).toBeDisabled();
        expect(screen.getByText('Натисніть «Застосувати»')).toBeInTheDocument();
    });

    it('applies the period and says how much of it the page shows', async () => {
        vi.mocked(directorApi.getActionLogsForPeriod).mockResolvedValue({
            rows: [log({ desc: 'Дія періоду 1' }), log({ desc: 'Дія періоду 2' })],
            total: 3,
            firstAt: '2026-08-01T09:00:00+03:00',
        });
        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Найновіша дія')).toBeInTheDocument());

        setDates('2026-10-01', '2026-10-20');
        await user.click(screen.getByRole('button', { name: 'Застосувати' }));

        await waitFor(() => expect(screen.getByText('Дія періоду 1')).toBeInTheDocument());
        expect(directorApi.getActionLogsForPeriod).toHaveBeenCalledWith('2026-10-01', '2026-10-20');
        expect(screen.queryByText('Найновіша дія')).not.toBeInTheDocument();
        expect(
            screen.getByText('Показано 2 з 3 за період — звузьте період або завантажте Excel'),
        ).toBeInTheDocument();

        // A page that holds the whole period still says the count, without
        // sending anybody to narrow it.
        vi.mocked(directorApi.getActionLogsForPeriod).mockResolvedValue({
            rows: [log({ desc: 'Дія періоду 3' }), log({ desc: 'Дія періоду 4' })],
            total: 2,
            firstAt: '2026-08-01T09:00:00+03:00',
        });
        setDates('2026-10-02', '2026-10-20');
        await user.click(screen.getByRole('button', { name: 'Застосувати' }));

        await waitFor(() => expect(screen.getByText('Дія періоду 3')).toBeInTheDocument());
        expect(screen.getByText('Показано 2 з 2 за період')).toBeInTheDocument();
        expect(screen.queryByText(/звузьте період або завантажте Excel/)).not.toBeInTheDocument();
    });

    it('downloads the applied period, never the draft, and says a refusal under the button', async () => {
        vi.mocked(directorApi.getActionLogsForPeriod).mockResolvedValue({
            rows: [log({ desc: 'Дія періоду' })],
            total: 1,
            firstAt: '2026-08-01T09:00:00+03:00',
        });
        vi.mocked(directorApi.downloadActionLogs)
            .mockResolvedValueOnce(undefined)
            .mockRejectedValueOnce(
                new ApiError(413, {
                    detail: 'За цей період 250 000 записів — забагато для одного файлу. Звузьте період (ліміт — 200 000 рядків).',
                }),
            );
        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Найновіша дія')).toBeInTheDocument());

        setDates('2026-10-01', '2026-10-20');
        await user.click(screen.getByRole('button', { name: 'Застосувати' }));
        const excel = screen.getByRole('button', { name: /Excel за період/ });
        await waitFor(() => expect(excel).toBeEnabled());
        await user.click(excel);
        await waitFor(() =>
            expect(directorApi.downloadActionLogs).toHaveBeenCalledWith('2026-10-01', '2026-10-20'),
        );
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();

        // A new «до» typed but not applied: the file waits for «Застосувати».
        fireEvent.change(screen.getByLabelText('Період до'), { target: { value: '2026-10-25' } });
        expect(excel).toBeDisabled();
        await user.click(screen.getByRole('button', { name: 'Застосувати' }));
        await waitFor(() => expect(excel).toBeEnabled());
        await user.click(excel);

        await waitFor(() =>
            expect(directorApi.downloadActionLogs).toHaveBeenLastCalledWith(
                '2026-10-01',
                '2026-10-25',
            ),
        );

        expect(await screen.findByRole('alert')).toHaveTextContent(/Звузьте період/);
        expect(screen.queryByText(/Успішно/)).not.toBeInTheDocument();
    });

    it("«Весь час» fills «від» with the first line's day and «до» with today", async () => {
        vi.mocked(directorApi.getActionLogsForPeriod).mockResolvedValue({
            rows: [log({ desc: 'Дія за весь час' })],
            total: 1,
            firstAt: '2026-08-01T09:00:00+03:00',
        });
        const user = userEvent.setup();
        renderTab();
        await waitFor(() => expect(screen.getByText('Найновіша дія')).toBeInTheDocument());

        await user.click(screen.getByRole('button', { name: 'Весь час' }));

        await waitFor(() => expect(screen.getByLabelText('Період від')).toHaveValue('2026-08-01'));
        expect(screen.getByLabelText('Період до')).toHaveValue(todayKyivISO());
        expect(directorApi.getActionLogsForPeriod).toHaveBeenCalledWith('', todayKyivISO());
        expect(await screen.findByText('Дія за весь час')).toBeInTheDocument();
        // The period closed on the first line's day, so the file is the list.
        const excel = screen.getByRole('button', { name: /Excel за період/ });
        expect(excel).toBeEnabled();
        await user.click(excel);
        await waitFor(() =>
            expect(directorApi.downloadActionLogs).toHaveBeenCalledWith(
                '2026-08-01',
                todayKyivISO(),
            ),
        );
    });
});
