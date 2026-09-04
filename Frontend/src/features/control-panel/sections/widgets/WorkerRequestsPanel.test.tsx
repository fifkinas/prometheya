import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import WorkerRequestsPanel from './WorkerRequestsPanel';
import { directorApi } from '@/api/director.api';
import type { WorkerRequest } from '@/api/payments.schema';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

/**
 * The office's side of the phone's three buttons.
 *
 * What is pinned here is the pair of rules that make the feature worth having:
 * a refusal must carry its reason (the server refuses one without, and the
 * button is disabled before it gets that far), and a verdict is only reported
 * as done when the server wrote it — the list is refetched afterwards rather
 * than patched, because a 409 means somebody else answered first.
 */

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getWorkerRequests: vi.fn(),
        answerWorkerRequest: vi.fn(),
    },
}));

// The card subscribes to the dashboard socket the way useDirectorData does.
// jsdom has no WebSocket worth opening, and what the wiring does is asserted
// in useDashboardChannel.test.tsx.
vi.mock('@/hooks/useDashboardChannel', () => ({
    useDashboardChannel: () => true,
}));

const request = (over: Partial<WorkerRequest> = {}): WorkerRequest => ({
    id: 1,
    worker_id: 7,
    worker_name: 'Коваль Іван',
    kind: 'payout',
    work_date: null,
    message: null,
    status: 'open',
    created_at: '2026-09-03T09:15:00+03:00',
    resolved_at: null,
    resolved_by_name: null,
    resolution_comment: null,
    ...over,
});

function renderPanel() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return {
        queryClient,
        ...render(
            <QueryClientProvider client={queryClient}>
                <ToastProvider>
                    <ConfirmProvider>
                        <WorkerRequestsPanel />
                    </ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>,
        ),
    };
}

/**
 * Press «Виконано» on the first open row and go through the dialog it opens.
 *
 * Resolving is irreversible and fires a Telegram message about somebody's
 * money, so it asks first — the row's button and the dialog's carry different
 * words on purpose, and this helper is what keeps every existing assertion
 * about the verdict itself unchanged.
 */
async function resolveFirst(user: ReturnType<typeof userEvent.setup>) {
    await user.click((await screen.findAllByText('Виконано'))[0]!);
    await user.click(await screen.findByRole('button', { name: 'Позначити виконаним' }));
}

describe('WorkerRequestsPanel', () => {
    beforeEach(() => {
        vi.mocked(directorApi.answerWorkerRequest).mockReset();
        vi.mocked(directorApi.getWorkerRequests).mockResolvedValue({
            open: [
                request(),
                request({
                    id: 2,
                    worker_name: 'Шевченко Ольга',
                    kind: 'dispute',
                    work_date: '2026-09-01',
                    message: 'Я був на роботі, а день стоїть як прогул',
                }),
            ],
            closed: [],
        });
    });

    it('lists what was asked, by whom, and in whose words', async () => {
        renderPanel();

        expect(await screen.findByText('Коваль Іван')).toBeInTheDocument();
        expect(screen.getByText('Виплата')).toBeInTheDocument();
        // A dispute names its day: without one there is nothing to check.
        expect(screen.getByText('Оскарження дня 01.09.2026')).toBeInTheDocument();
        expect(screen.getByText('«Я був на роботі, а день стоїть як прогул»')).toBeInTheDocument();
    });

    it('marks one as done and says whose ask it was', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.answerWorkerRequest).mockResolvedValue({
            status: 'success',
            request: {},
        });
        renderPanel();

        await resolveFirst(user);

        await waitFor(() =>
            expect(directorApi.answerWorkerRequest).toHaveBeenCalledWith(1, 'resolve', undefined),
        );
        expect(await screen.findByText(/Коваль Іван побачить відповідь/)).toBeInTheDocument();
    });

    it('refetches the list after a verdict instead of patching it', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.answerWorkerRequest).mockResolvedValue({
            status: 'success',
            request: {},
        });
        renderPanel();
        await screen.findByText('Коваль Іван');

        await resolveFirst(user);

        // Twice: the mount, and again once the server had answered. A row
        // somebody else closed first comes back as closed rather than staying
        // on screen as answerable (invariant 29).
        await waitFor(() =>
            expect(vi.mocked(directorApi.getWorkerRequests).mock.calls.length).toBeGreaterThan(1),
        );
    });

    it('asks before closing an ask, naming who and what will reach Telegram', async () => {
        // Resolving cannot be undone and sends the worker a message about their
        // money the moment it lands. The decline path already has a second
        // thought built in — the typed reason — and this one had none, on rows
        // stacked a thumb's width apart.
        const user = userEvent.setup();
        renderPanel();

        await user.click((await screen.findAllByText('Виконано'))[0]!);

        const dialog = await screen.findByRole('dialog');
        expect(within(dialog).getByText(/Коваль Іван/)).toBeInTheDocument();
        expect(within(dialog).getByText(/Telegram/)).toBeInTheDocument();
        expect(directorApi.answerWorkerRequest).not.toHaveBeenCalled();
    });

    it('sends nothing when the question is answered «Скасувати»', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click((await screen.findAllByText('Виконано'))[0]!);
        await user.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(directorApi.answerWorkerRequest).not.toHaveBeenCalled();
    });

    it('will not send a refusal with no reason in it', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click((await screen.findAllByText('Відхилити'))[0]!);

        const send = await screen.findByText('Надіслати відмову');
        expect(send.closest('button')).toBeDisabled();
        expect(directorApi.answerWorkerRequest).not.toHaveBeenCalled();
    });

    it('sends the refusal together with the words the worker will read', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.answerWorkerRequest).mockResolvedValue({
            status: 'success',
            request: {},
        });
        renderPanel();

        await user.click((await screen.findAllByText('Відхилити'))[0]!);
        await user.type(screen.getByLabelText('Причина відмови'), 'Виплата у пʼятницю');
        await user.click(screen.getByText('Надіслати відмову'));

        await waitFor(() =>
            expect(directorApi.answerWorkerRequest).toHaveBeenCalledWith(
                1,
                'decline',
                'Виплата у пʼятницю',
            ),
        );
        // Cleared and closed because the server wrote it, not because the
        // button was pressed.
        await waitFor(() =>
            expect(screen.queryByLabelText('Причина відмови')).not.toBeInTheDocument(),
        );
    });

    it('repeats a race refusal word for word', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.answerWorkerRequest).mockRejectedValue(
            new Error('Запит уже закрито (Директор Тест, 03.09 10:12)'),
        );
        renderPanel();

        await resolveFirst(user);

        expect(
            await screen.findByText('Запит уже закрито (Директор Тест, 03.09 10:12)'),
        ).toBeInTheDocument();
    });

    it('folds the answered ones away until they are asked for', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.getWorkerRequests).mockResolvedValue({
            open: [],
            closed: [
                request({
                    id: 9,
                    kind: 'raise',
                    status: 'declined',
                    resolved_at: '2026-09-02T16:00:00+03:00',
                    resolved_by_name: 'Директор Тест',
                    resolution_comment: 'Перегляд ставок у жовтні',
                }),
            ],
        });
        renderPanel();

        expect(await screen.findByText(/Відкритих запитів немає/)).toBeInTheDocument();
        expect(screen.queryByText('Перегляд ставок у жовтні')).not.toBeInTheDocument();

        await user.click(screen.getByText('Показати відповіді (1)'));

        expect(screen.getByText('Перегляд ставок у жовтні')).toBeInTheDocument();
        expect(screen.getByText(/Директор Тест/)).toBeInTheDocument();
    });
});
