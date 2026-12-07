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
        seeWorkerRequest: vi.fn(),
        handOverWorkerRequest: vi.fn(),
    },
    officeRequestFileUrl: (id: number) => `/api/v1/director/worker-requests/files/${id}`,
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

/**
 * «ЗК-3» (P-180 D4, D8, D11): the written requests in the same card — a tab
 * per part the server says is the reader's, a row that opens and by opening
 * tells the author «Прочитано», an answer that needs words at either end, and
 * the hand-over to another part.
 */
describe('WorkerRequestsPanel — the written requests', () => {
    const written = (over: Partial<WorkerRequest> = {}): WorkerRequest =>
        request({
            id: 31,
            worker_name: 'Вигадана Олена',
            worker_post: 'Пакувальниця',
            kind: 'other',
            message: 'Прошу перенести мою зміну з четверга на п’ятницю.',
            created_at: '2026-12-03T09:15:00+02:00',
            seen_at: null,
            files: [],
            ...over,
        });

    beforeEach(() => {
        vi.mocked(directorApi.answerWorkerRequest).mockReset();
        vi.mocked(directorApi.seeWorkerRequest).mockReset();
        vi.mocked(directorApi.handOverWorkerRequest).mockReset();
        vi.mocked(directorApi.seeWorkerRequest).mockResolvedValue({
            status: 'success',
            request: {},
        });
    });

    it('draws a tab only for the parts the server says are the reader’s', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.getWorkerRequests).mockResolvedValue({
            open: [
                written(),
                request({ id: 2, kind: 'pay', message: 'Чому за 28.11 шість годин?' }),
            ],
            closed: [],
            kinds: ['payout', 'raise', 'dispute', 'pay', 'other'],
        });
        renderPanel();

        const tabs = await screen.findAllByRole('tab');
        expect(tabs.map((t) => t.textContent)).toEqual(['Усі', 'Оплата', 'Інше']);
        expect(screen.getByText('Вигадана Олена')).toBeInTheDocument();
        expect(screen.getByText('Коваль Іван')).toBeInTheDocument();

        await user.click(screen.getByRole('tab', { name: 'Інше' }));

        expect(screen.getByText('Вигадана Олена')).toBeInTheDocument();
        expect(screen.queryByText('Коваль Іван')).not.toBeInTheDocument();
        // The header still counts every open request of the reader's parts.
        expect(screen.getByText('2')).toBeInTheDocument();
    });

    it('a reader of one part gets no tabs at all', async () => {
        vi.mocked(directorApi.getWorkerRequests).mockResolvedValue({
            open: [written({ kind: 'bug' })],
            closed: [],
            kinds: ['bug'],
        });
        renderPanel();

        expect(await screen.findByText('Вигадана Олена')).toBeInTheDocument();
        expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
    });

    it('opening an unread row marks it read, and the badge says so after the refetch', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.getWorkerRequests)
            .mockResolvedValueOnce({ open: [written()], closed: [], kinds: ['other'] })
            .mockResolvedValue({
                open: [
                    written({
                        seen_at: '2026-12-03T09:40:00+02:00',
                        seen_by_name: 'Тестова Ірина Олегівна',
                    }),
                ],
                closed: [],
                kinds: ['other'],
            });
        renderPanel();

        expect(await screen.findByText('нове')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: /Вигадана Олена/ }));

        await waitFor(() => expect(directorApi.seeWorkerRequest).toHaveBeenCalledWith(31));
        expect(await screen.findByText('прочитано')).toBeInTheDocument();
        expect(
            screen.getByText('Ви відкрили звернення 03.12 о 09:40 — працівник бачить «Прочитано».'),
        ).toBeInTheDocument();
    });

    it('does not mark again a row somebody already read', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.getWorkerRequests).mockResolvedValue({
            open: [
                written({
                    seen_at: '2026-12-03T09:40:00+02:00',
                    seen_by_name: 'Тестова Ірина Олегівна',
                }),
            ],
            closed: [],
            kinds: ['other'],
        });
        renderPanel();

        await user.click(await screen.findByRole('button', { name: /Вигадана Олена/ }));

        expect(
            screen.getByText(
                'Відкрито 03.12 о 09:40, Тестова І. О. — працівник бачить «Прочитано».',
            ),
        ).toBeInTheDocument();
        expect(directorApi.seeWorkerRequest).not.toHaveBeenCalled();
    });

    it('will not close a written request without words, whichever end', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.getWorkerRequests).mockResolvedValue({
            open: [written()],
            closed: [],
            kinds: ['other'],
        });
        vi.mocked(directorApi.answerWorkerRequest).mockResolvedValue({
            status: 'success',
            request: {},
        });
        renderPanel();
        await user.click(await screen.findByRole('button', { name: /Вигадана Олена/ }));

        const agree = screen.getByRole('button', { name: 'Погодити й відповісти' });
        const refuse = screen.getByRole('button', { name: 'Відмовити й відповісти' });
        expect(agree).toBeDisabled();
        expect(refuse).toBeDisabled();
        expect(
            screen.getByText('Без тексту відповіді звернення не закривається.'),
        ).toBeInTheDocument();

        await user.type(
            screen.getByLabelText('Відповідь працівнику'),
            'Погоджено, зміна в п’ятницю.',
        );
        await user.click(agree);

        await waitFor(() =>
            expect(directorApi.answerWorkerRequest).toHaveBeenCalledWith(
                31,
                'resolve',
                'Погоджено, зміна в п’ятницю.',
            ),
        );
        expect(
            await screen.findByText(/«Інше» — погоджено\. Вигадана Олена побачить/),
        ).toBeInTheDocument();
    });

    it('hands a request to another part and names the part', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.getWorkerRequests).mockResolvedValue({
            open: [written()],
            closed: [],
            kinds: ['other'],
        });
        vi.mocked(directorApi.handOverWorkerRequest).mockResolvedValue({
            status: 'success',
            request: {},
        });
        renderPanel();
        await user.click(await screen.findByRole('button', { name: /Вигадана Олена/ }));

        // The two other parts, never its own.
        expect(
            screen.queryByRole('button', { name: 'Передати керівництву' }),
        ).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Передати програмісту' }));

        await waitFor(() =>
            expect(directorApi.handOverWorkerRequest).toHaveBeenCalledWith(31, 'bug'),
        );
        expect(
            await screen.findByText('Звернення від Вигадана Олена передано: «Помилка в програмі»'),
        ).toBeInTheDocument();
    });

    it('shows a bug report’s files, its context and who passed it on', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.getWorkerRequests).mockResolvedValue({
            open: [
                written({
                    kind: 'bug',
                    seen_at: '2026-12-05T14:20:00+02:00',
                    handed_at: '2026-12-05T09:20:00+02:00',
                    handed_by_name: 'Шевченко Наталія Миколаївна',
                    handed_from: 'other',
                    context: { version: '1.02.55', page: '/station/a1_0', online: true },
                    files: [
                        {
                            id: 5,
                            kind: 'photo',
                            content_type: 'image/webp',
                            byte_count: 2_400_000,
                            filename: 'a.webp',
                        },
                        {
                            id: 6,
                            kind: 'video',
                            content_type: 'video/mp4',
                            byte_count: 22_000_000,
                            filename: 'b.mp4',
                            duration_ms: 14_000,
                        },
                    ],
                }),
            ],
            closed: [],
            kinds: ['bug'],
        });
        renderPanel();

        expect(await screen.findByText('1 фото, 1 відео')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: /Вигадана Олена/ }));

        expect(
            screen.getByText('Передано програмісту 05.12 о 09:20 — Шевченко Н. М.'),
        ).toBeInTheDocument();
        expect(screen.getByText('Що надіслала програма')).toBeInTheDocument();
        expect(screen.getByText('1.02.55')).toBeInTheDocument();
        expect(screen.getByText('є')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Виправлено — відповісти' })).toBeDisabled();
        expect(
            screen.getByRole('button', { name: 'Передати тим, хто веде оплату' }),
        ).toBeInTheDocument();
    });
});
