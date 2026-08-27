import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import AuditTab from './AuditTab';
import { directorApi, type ActionLog } from '@/api/director.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

vi.mock('@/api/director.api', () => ({
    directorApi: { getActionLogs: vi.fn(), deleteActionLog: vi.fn() },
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

function renderTab(canDelete = false) {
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
    return render(<AuditTab canDelete={canDelete} />, { wrapper });
}

describe('AuditTab', () => {
    beforeEach(() => {
        nextId = 1;
        vi.clearAllMocks();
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

        await user.click(screen.getByRole('tab', { name: /Люди/ }));

        expect(screen.getByText('Додано працівника')).toBeInTheDocument();
        expect(screen.queryByText('Відмітив зміну')).not.toBeInTheDocument();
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

        await user.click(screen.getByRole('tab', { name: /Люди/ }));
        expect(screen.queryByText('Щось нове')).not.toBeInTheDocument();

        await user.click(screen.getByRole('tab', { name: /Усі/ }));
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

        expect(within(screen.getByRole('tab', { name: /Усі/ })).getByText('3')).toBeInTheDocument();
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

        await user.click(screen.getByRole('tab', { name: /Люди/ }));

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
        await user.click(screen.getByRole('tab', { name: /Люди/ }));

        await user.type(screen.getByLabelText('Пошук'), 'Додано');
        await user.clear(screen.getByLabelText('Пошук'));

        expect(screen.getByRole('tab', { name: /Люди/ })).toHaveAttribute('aria-selected', 'true');
        expect(screen.getByRole('tab', { name: /Усі/ })).toHaveAttribute('aria-selected', 'false');
        expect(screen.queryByText('Відмітив зміну')).not.toBeInTheDocument();
    });

    describe('deleting one line', () => {
        it('offers no bin to somebody without the right', async () => {
            vi.mocked(directorApi.getActionLogs).mockResolvedValue([log({ desc: 'Єдина дія' })]);

            renderTab();
            await waitFor(() => expect(screen.getByText('Єдина дія')).toBeInTheDocument());

            // Absent rather than disabled: a control that says «you may not» on
            // every screen but one is noise on all of them.
            expect(
                screen.queryByRole('button', { name: /Видалити запис/ }),
            ).not.toBeInTheDocument();
        });

        it('asks before it deletes, quoting the line back', async () => {
            vi.mocked(directorApi.getActionLogs).mockResolvedValue([
                log({ id: 412, desc: 'Змінено телефон' }),
            ]);
            vi.mocked(directorApi.deleteActionLog).mockResolvedValue({
                status: 'success',
                deleted_id: 412,
            });

            const user = userEvent.setup();
            renderTab(true);
            await waitFor(() => expect(screen.getByText('Змінено телефон')).toBeInTheDocument());

            await user.click(screen.getByRole('button', { name: 'Видалити запис №412' }));

            const dialog = screen.getByRole('dialog');
            expect(dialog).toHaveTextContent('Видалити запис №412?');
            expect(dialog).toHaveTextContent('Змінено телефон');
            expect(directorApi.deleteActionLog).not.toHaveBeenCalled();

            await user.click(within(dialog).getByRole('button', { name: 'Видалити' }));

            expect(directorApi.deleteActionLog).toHaveBeenCalledWith(412);
        });

        it('leaves the line alone when the question is answered no', async () => {
            vi.mocked(directorApi.getActionLogs).mockResolvedValue([
                log({ id: 7, desc: 'Змінено телефон' }),
            ]);

            const user = userEvent.setup();
            renderTab(true);
            await waitFor(() => expect(screen.getByText('Змінено телефон')).toBeInTheDocument());

            await user.click(screen.getByRole('button', { name: 'Видалити запис №7' }));
            await user.click(
                within(screen.getByRole('dialog')).getByRole('button', { name: 'Скасувати' }),
            );

            expect(directorApi.deleteActionLog).not.toHaveBeenCalled();
            expect(screen.getByText('Змінено телефон')).toBeInTheDocument();
        });

        it('says why the server refused instead of looking like it worked', async () => {
            // Invariant 29: a write the server refused is never reported as done.
            // The server refuses the record OF a deletion with a 409, and that
            // sentence is the only thing that explains why the row is still there.
            vi.mocked(directorApi.getActionLogs).mockResolvedValue([
                log({ id: 9, action: 'Журнал', desc: 'Видалено запис журналу №8' }),
            ]);
            vi.mocked(directorApi.deleteActionLog).mockRejectedValue(
                new Error('Це запис про видалення — його видалити не можна'),
            );

            const user = userEvent.setup();
            renderTab(true);
            await waitFor(() =>
                expect(screen.getByText('Видалено запис журналу №8')).toBeInTheDocument(),
            );

            await user.click(screen.getByRole('button', { name: 'Видалити запис №9' }));
            await user.click(
                within(screen.getByRole('dialog')).getByRole('button', { name: 'Видалити' }),
            );

            expect(
                await screen.findByText('Це запис про видалення — його видалити не можна'),
            ).toBeInTheDocument();
            expect(screen.getByText('Видалено запис журналу №8')).toBeInTheDocument();
        });

        it('re-reads the journal afterwards rather than crossing the row out', async () => {
            // The server writes a NEW line saying the old one is gone, so the
            // journal after a deletion is not the journal before it minus a row.
            vi.mocked(directorApi.getActionLogs)
                .mockResolvedValueOnce([log({ id: 5, desc: 'Змінено фото' })])
                .mockResolvedValue([
                    log({ id: 6, action: 'Журнал', desc: 'Видалено запис журналу №5' }),
                ]);
            vi.mocked(directorApi.deleteActionLog).mockResolvedValue({
                status: 'success',
                deleted_id: 5,
            });

            const user = userEvent.setup();
            renderTab(true);
            await waitFor(() => expect(screen.getByText('Змінено фото')).toBeInTheDocument());

            await user.click(screen.getByRole('button', { name: 'Видалити запис №5' }));
            await user.click(
                within(screen.getByRole('dialog')).getByRole('button', { name: 'Видалити' }),
            );

            expect(await screen.findByText('Видалено запис журналу №5')).toBeInTheDocument();
            expect(screen.queryByText('Змінено фото')).not.toBeInTheDocument();
        });
    });
});
