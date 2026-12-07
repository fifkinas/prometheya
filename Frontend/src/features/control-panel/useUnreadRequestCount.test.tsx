import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { directorApi, type WorkerRequestsBoard } from '@/api/director.api';
import type { WorkerRequest } from '@/api/payments.schema';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';

import WorkerRequestsPanel from './sections/widgets/WorkerRequestsPanel';
import { countUnread, useUnreadRequestCount } from './useUnreadRequestCount';

/**
 * «ЗК-4»: the menu's «нове» while a «Звернення» waits unread — counted from the
 * card's own read, exactly the rows the card marks «Прочитано» when opened.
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
vi.mock('@/hooks/useDashboardChannel', () => ({ useDashboardChannel: vi.fn(() => false) }));

const row = (over: Partial<WorkerRequest>): WorkerRequest => ({
    id: 1,
    worker_id: 7,
    worker_name: 'Вигадана Олена',
    kind: 'other',
    work_date: null,
    message: 'Прошу перенести зміну.',
    status: 'open',
    created_at: '2026-12-03T09:15:00+02:00',
    resolved_at: null,
    resolved_by_name: null,
    resolution_comment: null,
    seen_at: null,
    files: [],
    ...over,
});

const board = (open: WorkerRequest[], closed: WorkerRequest[] = []): WorkerRequestsBoard => ({
    open,
    closed,
    kinds: ['payout', 'raise', 'dispute', 'pay', 'other', 'bug'],
});

function client() {
    return new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('countUnread («ЗК-4»)', () => {
    it('counts the open written requests nobody has opened, and nothing else', () => {
        const count = countUnread(
            board(
                [
                    row({ id: 1, kind: 'other' }),
                    row({ id: 2, kind: 'pay' }),
                    row({ id: 3, kind: 'bug' }),
                    // Opened already: the author has «Прочитано».
                    row({ id: 4, seen_at: '2026-12-03T09:40:00+02:00' }),
                    // The old pay asks are never opened, so never «seen».
                    row({ id: 5, kind: 'payout', message: null }),
                    row({ id: 6, kind: 'raise', message: null }),
                    row({ id: 7, kind: 'dispute', work_date: '2026-12-01' }),
                ],
                // Closed, even unseen: answered is not waiting.
                [row({ id: 8, status: 'resolved', resolution_comment: 'Зроблено.' })],
            ),
        );

        expect(count).toBe(3);
    });

    it('is zero for an empty board', () => {
        expect(countUnread(board([]))).toBe(0);
    });
});

describe('useUnreadRequestCount («ЗК-4»)', () => {
    it('reads the card’s list under its key and listens for the same signal', async () => {
        vi.mocked(directorApi.getWorkerRequests).mockResolvedValue(
            board([row({ id: 1 }), row({ id: 2, kind: 'payout', message: null })]),
        );
        const qc = client();
        const wrapper = ({ children }: { children: ReactNode }) => (
            <QueryClientProvider client={qc}>{children}</QueryClientProvider>
        );

        const { result } = renderHook(() => useUnreadRequestCount(true), { wrapper });

        await waitFor(() => expect(result.current).toBe(1));
        expect(useDashboardChannel).toHaveBeenCalledWith(
            ['director', 'payments', 'worker-requests'],
            true,
        );
        expect(qc.getQueryData(['director', 'payments', 'worker-requests'])).toEqual(
            expect.objectContaining({ open: expect.any(Array) }),
        );
    });

    it('asks the server nothing for a viewer who reads none of the three parts', () => {
        const qc = client();
        const wrapper = ({ children }: { children: ReactNode }) => (
            <QueryClientProvider client={qc}>{children}</QueryClientProvider>
        );

        const { result } = renderHook(() => useUnreadRequestCount(false), { wrapper });

        expect(result.current).toBe(0);
        expect(directorApi.getWorkerRequests).not.toHaveBeenCalled();
        expect(useDashboardChannel).toHaveBeenCalledWith(
            ['director', 'payments', 'worker-requests'],
            false,
        );
    });

    it('goes out when the card opens the last unread row, not before', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.seeWorkerRequest).mockResolvedValue({
            status: 'success',
            request: {},
        } as unknown as Awaited<ReturnType<typeof directorApi.seeWorkerRequest>>);
        vi.mocked(directorApi.getWorkerRequests)
            .mockResolvedValueOnce(board([row({ id: 31 })]))
            .mockResolvedValue(board([row({ id: 31, seen_at: '2026-12-03T09:40:00+02:00' })]));
        const qc = client();

        function Count() {
            return <p>unread:{useUnreadRequestCount(true)}</p>;
        }
        render(
            <QueryClientProvider client={qc}>
                <ToastProvider>
                    <ConfirmProvider>
                        <Count />
                        <WorkerRequestsPanel />
                    </ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>,
        );

        expect(await screen.findByText('unread:1')).toBeInTheDocument();
        // One read for the mark and the card.
        expect(directorApi.getWorkerRequests).toHaveBeenCalledTimes(1);

        await user.click(screen.getByRole('button', { name: /Вигадана Олена/ }));

        await waitFor(() => expect(directorApi.seeWorkerRequest).toHaveBeenCalledWith(31));
        expect(await screen.findByText('unread:0')).toBeInTheDocument();
    });
});
