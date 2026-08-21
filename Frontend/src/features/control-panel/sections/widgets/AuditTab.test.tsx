import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import AuditTab from './AuditTab';
import { directorApi, type ActionLog } from '@/api/director.api';

vi.mock('@/api/director.api', () => ({
    directorApi: { getActionLogs: vi.fn() },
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

function renderTab() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    return render(<AuditTab />, { wrapper });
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
});
