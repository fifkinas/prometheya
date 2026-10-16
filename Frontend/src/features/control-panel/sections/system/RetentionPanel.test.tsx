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

/** The bounds the server sends with the value — the CHECK on the row. */
const BOUNDS: RetentionSettings['bounds'] = {
    session_history_days: { min: 7, max: 365, message: 'Історія сеансів — від 7 до 365 днів' },
};

/** The window the plant shipped with, which the migration seeded the row from. */
const SEEDED: RetentionSettings = {
    session_history_days: 30,
    bounds: BOUNDS,
};

const THE_RULE =
    'Журнал, зміни, явка і виробіток зберігаються назавжди (правило власника, 16.10.2026). ' +
    'Видаляються лише технічні записи: сеанси за вікном нижче і зниклі пристрої через 30 днів.';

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

describe('RetentionPanel («К-N5», one window since «Ш-1»)', () => {
    it('draws the one window and states the rule above it', async () => {
        vi.mocked(directorApi.getRetentionSettings).mockResolvedValue(SEEDED);
        renderPanel();

        expect(await screen.findByLabelText('Історія сеансів, днів')).toHaveValue(30);
        expect(screen.getByText(THE_RULE)).toBeInTheDocument();
        // The three business windows «Ш-1» removed are gone from the card.
        expect(screen.queryByLabelText('Зміни, днів')).not.toBeInTheDocument();
        expect(screen.queryByLabelText('Журнал працівника, днів')).not.toBeInTheDocument();
        expect(screen.queryByLabelText('Косметичні записи журналу, днів')).not.toBeInTheDocument();
        expect(screen.getAllByRole('spinbutton')).toHaveLength(1);
        // The range in the hint is composed from the served bounds, and the
        // session line says what the cleanup actually measures.
        expect(screen.getByText(/Від 7 до 365\./)).toHaveTextContent(
            'останнього використання пристрою',
        );
        // Nothing has moved yet, so the only thing the button could do is fail.
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeDisabled();
    });

    it('names the floor and refuses to send a window under it', async () => {
        vi.mocked(directorApi.getRetentionSettings).mockResolvedValue(SEEDED);
        const user = userEvent.setup();
        renderPanel();

        const sessions = await screen.findByLabelText('Історія сеансів, днів');
        await user.clear(sessions);
        await user.type(sessions, '6');

        expect(screen.getByText('Історія сеансів — від 7 до 365 днів')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeDisabled();
        expect(directorApi.saveRetentionSettings).not.toHaveBeenCalled();
    });

    it('refuses by the floor the server sent, not by a copy of its own', async () => {
        // The card holds no bounds table. A floor moved by a later migration
        // reaches it with the next GET, and this is what proves it: the server
        // answers 14 and the field refuses 10, which no constant here allows.
        vi.mocked(directorApi.getRetentionSettings).mockResolvedValue({
            ...SEEDED,
            bounds: {
                session_history_days: {
                    min: 14,
                    max: 365,
                    message: 'Історія сеансів — від 14 до 365 днів',
                },
            },
        });
        const user = userEvent.setup();
        renderPanel();

        const sessions = await screen.findByLabelText('Історія сеансів, днів');
        expect(sessions).toHaveAttribute('min', '14');
        await user.clear(sessions);
        await user.type(sessions, '10');

        expect(screen.getByText('Історія сеансів — від 14 до 365 днів')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeDisabled();
        expect(directorApi.saveRetentionSettings).not.toHaveBeenCalled();
    });

    it('sends the window that moved and nothing else', async () => {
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

        expect(directorApi.saveRetentionSettings).toHaveBeenCalledWith({
            session_history_days: 90,
        });
        expect(await screen.findByText('Термін історії сеансів збережено')).toBeInTheDocument();
    });

    it('says what the server refused and leaves the field alone', async () => {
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
