import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { directorApi, type RetentionSettings } from '@/api/director.api';
import { ToastProvider } from '@/components/ui';
import RetentionPanel from './RetentionPanel';

vi.mock('@/api/director.api', () => ({
    directorApi: { getRetentionSettings: vi.fn(), saveRetentionSettings: vi.fn() },
}));

/** The bounds the server sends with the values — the CHECKs on the row. */
const BOUNDS: RetentionSettings['bounds'] = {
    shift_days: { min: 30, max: 3650, message: 'Зміни зберігаються щонайменше 30 днів' },
    worker_journal_days: {
        min: 30,
        max: 3650,
        message: 'Журнал працівника зберігається щонайменше 30 днів',
    },
    cosmetic_journal_days: {
        min: 7,
        max: 3650,
        message: 'Косметичні записи журналу — щонайменше 7 днів',
    },
    session_history_days: { min: 7, max: 365, message: 'Історія сеансів — від 7 до 365 днів' },
};

/** The windows the plant shipped with, which the migration seeded the row from. */
const SEEDED: RetentionSettings = {
    shift_days: 60,
    worker_journal_days: 60,
    cosmetic_journal_days: 30,
    session_history_days: 30,
    bounds: BOUNDS,
};

function renderPanel() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <RetentionPanel />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('RetentionPanel («К-N5»)', () => {
    it('draws the four windows and names what no window reaches', async () => {
        vi.mocked(directorApi.getRetentionSettings).mockResolvedValue(SEEDED);
        renderPanel();

        expect(await screen.findByLabelText('Зміни, днів')).toHaveValue(60);
        expect(screen.getByLabelText('Журнал працівника, днів')).toHaveValue(60);
        expect(screen.getByLabelText('Косметичні записи журналу, днів')).toHaveValue(30);
        expect(screen.getByLabelText('Історія сеансів, днів')).toHaveValue(30);
        // The range in the hint is composed from the served bounds, and the
        // session line says what the cleanup actually measures.
        expect(screen.getByText(/Від 7 до 365\./)).toHaveTextContent(
            'останнього використання пристрою',
        );
        expect(screen.getByText(/Зберігається назавжди/)).toHaveTextContent('зарплатні відомості');
        // Nothing has moved yet, so the only thing the button could do is fail.
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeDisabled();
    });

    it('names the floor and refuses to send a window under it', async () => {
        vi.mocked(directorApi.getRetentionSettings).mockResolvedValue(SEEDED);
        const user = userEvent.setup();
        renderPanel();

        const shifts = await screen.findByLabelText('Зміни, днів');
        await user.clear(shifts);
        await user.type(shifts, '29');

        expect(screen.getByText('Зміни зберігаються щонайменше 30 днів')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeDisabled();
        expect(directorApi.saveRetentionSettings).not.toHaveBeenCalled();
    });

    it('refuses by the floor the server sent, not by a copy of its own', async () => {
        // The card holds no bounds table. A floor moved by a later migration
        // reaches it with the next GET, and this is what proves it: the server
        // answers 45 and the field refuses 40, which no constant here allows.
        vi.mocked(directorApi.getRetentionSettings).mockResolvedValue({
            ...SEEDED,
            bounds: {
                ...BOUNDS,
                shift_days: {
                    min: 45,
                    max: 3650,
                    message: 'Зміни зберігаються щонайменше 45 днів',
                },
            },
        });
        const user = userEvent.setup();
        renderPanel();

        const shifts = await screen.findByLabelText('Зміни, днів');
        expect(shifts).toHaveAttribute('min', '45');
        await user.clear(shifts);
        await user.type(shifts, '40');

        expect(screen.getByText('Зміни зберігаються щонайменше 45 днів')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeDisabled();
        expect(directorApi.saveRetentionSettings).not.toHaveBeenCalled();
    });

    it('sends only the windows that moved', async () => {
        vi.mocked(directorApi.getRetentionSettings).mockResolvedValue(SEEDED);
        vi.mocked(directorApi.saveRetentionSettings).mockResolvedValue({
            ...SEEDED,
            session_history_days: 90,
            changed: true,
        });
        const user = userEvent.setup();
        renderPanel();

        const sessions = await screen.findByLabelText('Історія сеансів, днів');
        await user.clear(sessions);
        await user.type(sessions, '90');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        // The three untouched windows are absent from the payload: a browser
        // left open all afternoon must not write back numbers it read before
        // somebody else changed them.
        expect(directorApi.saveRetentionSettings).toHaveBeenCalledWith({
            session_history_days: 90,
        });
        expect(await screen.findByText('Терміни зберігання збережено')).toBeInTheDocument();
    });

    it('says what the server refused and leaves the fields alone', async () => {
        vi.mocked(directorApi.getRetentionSettings).mockResolvedValue(SEEDED);
        vi.mocked(directorApi.saveRetentionSettings).mockRejectedValue(
            new Error('Історія сеансів — від 7 до 365 днів'),
        );
        const user = userEvent.setup();
        renderPanel();

        const sessions = await screen.findByLabelText('Історія сеансів, днів');
        await user.clear(sessions);
        await user.type(sessions, '200');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(await screen.findByText('Історія сеансів — від 7 до 365 днів')).toBeInTheDocument();
        expect(screen.getByLabelText('Історія сеансів, днів')).toHaveValue(200);
    });
});
