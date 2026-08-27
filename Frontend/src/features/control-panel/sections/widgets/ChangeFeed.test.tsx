import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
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
 *
 * Since 27.08.2026 the card is a notification and not a fixture: it draws
 * nothing at all when nothing is new, shows three lines when something is, and
 * puts the rest behind one window rather than eight rows of yesterday between
 * the director and the roster.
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

/** Twelve lines — four pages of five, three of which the card does not show. */
const MANY = Array.from({ length: 12 }, (_, i) => entry(100 - i, `Подія номер ${100 - i}`));

function renderFeed(goToJournal?: () => void) {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    return render(<ChangeFeed goToJournal={goToJournal} />, { wrapper });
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

    it('shows only what is new, not the acknowledged rows around it', async () => {
        localStorage.setItem('director_seen_log_id', '29');
        renderFeed();

        expect(await screen.findByText('Відкликано зміну за 21.08')).toBeInTheDocument();
        // Read yesterday and still on the screen today is what made the card
        // a hundred pixels of noise.
        expect(screen.queryByText('Перезаписано явку: Іваненко Іван')).not.toBeInTheDocument();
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

    it('draws nothing at all once everything has been acknowledged', async () => {
        localStorage.setItem('director_seen_log_id', '30');
        const { container } = renderFeed();

        // Waited for, not asserted on the first frame: the query resolves a
        // tick later, and a card that appears after the assertion would pass.
        await vi.waitFor(() => expect(directorApi.getActionLogs).toHaveBeenCalled());
        expect(container).toBeEmptyDOMElement();
    });

    it('draws nothing at all on a plant whose journal is empty', async () => {
        vi.mocked(directorApi.getActionLogs).mockResolvedValue([]);
        const { container } = renderFeed();

        await vi.waitFor(() => expect(directorApi.getActionLogs).toHaveBeenCalled());
        expect(container).toBeEmptyDOMElement();
    });

    describe('«Показати всі»', () => {
        it('is absent while three lines are the whole story', async () => {
            renderFeed();

            expect(await screen.findByText('Відкликано зміну за 21.08')).toBeInTheDocument();
            expect(screen.queryByRole('button', { name: /Показати всі/ })).not.toBeInTheDocument();
        });

        it('shows three of twelve on the card and says how many there are', async () => {
            vi.mocked(directorApi.getActionLogs).mockResolvedValue(MANY);
            renderFeed();

            expect(await screen.findByText('Подія номер 100')).toBeInTheDocument();
            expect(screen.getByText('Подія номер 98')).toBeInTheDocument();
            expect(screen.queryByText('Подія номер 97')).not.toBeInTheDocument();
            expect(screen.getByRole('button', { name: 'Показати всі (12)' })).toBeInTheDocument();
        });

        it('opens a window that pages five at a time', async () => {
            const user = userEvent.setup();
            vi.mocked(directorApi.getActionLogs).mockResolvedValue(MANY);
            renderFeed();

            await user.click(await screen.findByRole('button', { name: 'Показати всі (12)' }));

            const dialog = screen.getByRole('dialog');
            expect(dialog).toHaveTextContent('Подія номер 96');
            expect(dialog).not.toHaveTextContent('Подія номер 95');

            await user.click(screen.getByRole('button', { name: 'Сторінка 2' }));

            expect(screen.getByRole('dialog')).toHaveTextContent('Подія номер 95');
            expect(screen.getByRole('dialog')).not.toHaveTextContent('Подія номер 96');
        });

        it('walks forward with the arrow to the last page', async () => {
            const user = userEvent.setup();
            vi.mocked(directorApi.getActionLogs).mockResolvedValue(MANY);
            renderFeed();

            await user.click(await screen.findByRole('button', { name: 'Показати всі (12)' }));
            await user.click(screen.getByRole('button', { name: 'Наступна сторінка' }));
            await user.click(screen.getByRole('button', { name: 'Наступна сторінка' }));

            // Twelve rows, five to a page: the third page holds the last two.
            expect(screen.getByRole('dialog')).toHaveTextContent('Подія номер 89');
        });

        it('hands the reader over to the journal for anything older', async () => {
            const user = userEvent.setup();
            const goToJournal = vi.fn();
            vi.mocked(directorApi.getActionLogs).mockResolvedValue(MANY);
            renderFeed(goToJournal);

            await user.click(await screen.findByRole('button', { name: 'Показати всі (12)' }));
            await user.click(screen.getByRole('button', { name: 'Перейти в журнал' }));

            expect(goToJournal).toHaveBeenCalledTimes(1);
            expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        });

        it('offers no journal button where nothing can switch the tab', async () => {
            const user = userEvent.setup();
            vi.mocked(directorApi.getActionLogs).mockResolvedValue(MANY);
            renderFeed();

            await user.click(await screen.findByRole('button', { name: 'Показати всі (12)' }));

            expect(
                screen.queryByRole('button', { name: 'Перейти в журнал' }),
            ).not.toBeInTheDocument();
        });

        it('acknowledging from inside the window closes the card with it', async () => {
            const user = userEvent.setup();
            vi.mocked(directorApi.getActionLogs).mockResolvedValue(MANY);
            const { container } = renderFeed();

            await user.click(await screen.findByRole('button', { name: 'Показати всі (12)' }));
            const dialog = screen.getByRole('dialog');
            await user.click(
                // Two buttons say «Переглянуто» while the window is open — the
                // card's own and the window's. This is the window's.
                within(dialog).getByRole('button', { name: 'Переглянуто' }),
            );

            expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
            expect(container).toBeEmptyDOMElement();
            expect(localStorage.getItem('director_seen_log_id')).toBe('100');
        });
    });
});
