import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { directorApi, type ActionLog } from '@/api/director.api';
import ChangeFeed from './ChangeFeed';

/**
 * «Що змінилося» — the half of «Огляд» that is not the present tense.
 *
 * Everything else on that screen says what the plant looks like now. Nothing
 * said what moved: a shift pulled back, an attendance mark overwritten, a
 * battery retired were all recorded and all findable only by opening «Журнал»
 * and reading it (C-14). What makes this a feed rather than a short journal is
 * the watermark — so that is what these tests are about.
 */
vi.mock('@/api/director.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/director.api')>();
    return { ...actual, directorApi: { getActionLogs: vi.fn() } };
});

const entry = (id: number, desc: string): ActionLog => ({
    id,
    admin: 'Директор Петро',
    action: 'Зміна',
    desc,
    time: '21.08 14:31',
    at: '2026-08-21T14:31:00+03:00',
});

const LOGS = [
    entry(30, 'Відкликано зміну за 21.08'),
    entry(29, 'Перезаписано явку: Іваненко Іван'),
    entry(28, 'Батарею PRO-6S3P виведено з ужитку'),
];

function renderFeed() {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    return render(<ChangeFeed />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    vi.mocked(directorApi.getActionLogs).mockResolvedValue(LOGS);
});

describe('ChangeFeed', () => {
    it('lists what was done, newest first', async () => {
        renderFeed();

        expect(await screen.findByText('Відкликано зміну за 21.08')).toBeInTheDocument();
        expect(screen.getByText('Перезаписано явку: Іваненко Іван')).toBeInTheDocument();
    });

    it('counts everything as new on a browser that has never acknowledged', async () => {
        renderFeed();

        expect(await screen.findByText('3 нових')).toBeInTheDocument();
    });

    it('counts only what happened past the watermark', async () => {
        localStorage.setItem('director_seen_log_id', '29');
        renderFeed();

        expect(await screen.findByText('1 нових')).toBeInTheDocument();
        // In words as well as in colour: the mark is a state, and a state told
        // only by a border is one some people on this floor cannot read.
        expect(screen.getAllByText('Нове')).toHaveLength(1);
    });

    it('keeps the mark up until it is acknowledged, not until it is rendered', async () => {
        const user = userEvent.setup();
        renderFeed();

        // A glance is not an acknowledgement — the count survives the render
        // that showed it, and goes only when the button is pressed.
        expect(await screen.findByText('3 нових')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Переглянуто' }));

        expect(screen.queryByText('3 нових')).not.toBeInTheDocument();
        expect(screen.queryByText('Нове')).not.toBeInTheDocument();
        expect(localStorage.getItem('director_seen_log_id')).toBe('30');
    });

    it('offers nothing to acknowledge when nothing is new', async () => {
        localStorage.setItem('director_seen_log_id', '30');
        renderFeed();

        expect(await screen.findByText('Відкликано зміну за 21.08')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Переглянуто' })).not.toBeInTheDocument();
    });

    it('says what will collect here before anything has', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([]);
        renderFeed();

        expect(await screen.findByText('Поки без змін')).toBeInTheDocument();
    });
});
