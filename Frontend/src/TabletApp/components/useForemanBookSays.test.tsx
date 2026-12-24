/**
 * What the foreman's book says when a press or a read of it fails («АУ-1»).
 *
 * The save bar draws `statusMsg`, so each sentence here is on a screen. Every
 * query and mutation is the real one and only the API is replaced: a stub
 * cannot answer whether React Query calls the function at all while the device
 * is offline, or what the hook reads after a refetch failed.
 */
import { onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import * as idb from 'idb-keyval';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, NetworkError, NOT_SENT_OFFLINE } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';
import { useForemanDashboard } from './useForemanDashboard';

let confirmAnswer = true;
vi.mock('@/components/ui', () => ({ useConfirm: () => () => Promise.resolve(confirmAnswer) }));
vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());

type Book = Awaited<ReturnType<typeof foremanApi.getCurrentShift>>;

const PRESENT = { worker_id: 5, is_present: true, hours: 9, minutes: 0, absence_reason: null };
const book = (over: { shift_id?: number; shift_status?: string } = {}): Book =>
    ({
        shift_id: 42,
        shift_status: 'draft',
        attendances: [PRESENT],
        others_comments: [],
        ...over,
    }) as unknown as Book;

/** nginx while the backend container is swapped: a status and no sentence. */
const PROXY = new ApiError(502, {});

let queryClient: QueryClient;

async function openBook(status: 'draft' | 'closed' = 'draft') {
    vi.spyOn(foremanApi, 'getCurrentShift').mockResolvedValue(book({ shift_status: status }));
    const hook = renderHook(() => useForemanDashboard({ foremanCode: 'F1' }), {
        wrapper: ({ children }) => (
            <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
        ),
    });
    await waitFor(() => expect(hook.result.current.state.currentShiftId).toBe(42));
    return hook;
}

/** Everything a settled promise still has to do. */
const settle = () => act(async () => void (await new Promise((done) => setTimeout(done, 50))));

beforeEach(() => {
    confirmAnswer = true;
    (idb as unknown as { _store: Map<string, unknown> })._store.clear();
    queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.spyOn(foremanApi, 'getWorkers').mockResolvedValue([]);
    vi.spyOn(foremanApi, 'getShiftDay').mockRejectedValue(new Error('not asked here'));
});
afterEach(() => {
    onlineManager.setOnline(true);
    vi.restoreAllMocks();
});

describe('a correction after an offline hand-in', () => {
    async function handedInOffline() {
        vi.spyOn(foremanApi, 'syncShift').mockRejectedValue(new NetworkError(NOT_SENT_OFFLINE));
        const hook = await openBook();
        act(() => onlineManager.setOnline(false));
        await act(() => hook.result.current.actions.executeCloseShift());
        await waitFor(() => expect(hook.result.current.state.shiftStatus).toBe('closed'));
        return hook;
    }

    it('says at once that the recall did not go, takes the edit back, and recalls nothing later', async () => {
        const reopen = vi
            .spyOn(foremanApi, 'reopenShift')
            .mockRejectedValue(new NetworkError(NOT_SENT_OFFLINE));
        const mark = vi.spyOn(foremanApi, 'updateAttendance');
        const { result } = await handedInOffline();

        act(() => result.current.actions.toggleAttendance(5));

        await waitFor(() => expect(reopen).toHaveBeenCalledTimes(1));
        await waitFor(() =>
            expect(result.current.state.statusMsg).toMatchObject({
                text: NOT_SENT_OFFLINE,
                type: 'error',
            }),
        );
        // The report waiting on the device holds nine hours: so does the screen.
        expect(result.current.state.attendance[5]).toMatchObject({ isPresent: true, hours: 9 });

        act(() => onlineManager.setOnline(true));
        await settle();
        expect(reopen).toHaveBeenCalledTimes(1);
        expect(mark).not.toHaveBeenCalled();
    });

    it('puts the hours back when he declines the recall, link or no link', async () => {
        confirmAnswer = false;
        const { result } = await handedInOffline();

        act(() => result.current.actions.handleHoursChange(5, '4'));
        expect(result.current.state.attendance[5]?.hours).toBe(4);
        act(() => result.current.actions.handleHoursBlur(5));

        await waitFor(() => expect(result.current.state.attendance[5]?.hours).toBe(9));
    });

    it('drops the failed recall with the next tap', async () => {
        vi.spyOn(foremanApi, 'reopenShift').mockRejectedValue(new NetworkError(NOT_SENT_OFFLINE));
        const { result } = await handedInOffline();
        act(() => result.current.actions.toggleAttendance(5));
        await waitFor(() => expect(result.current.state.statusMsg.text).toBe(NOT_SENT_OFFLINE));

        confirmAnswer = false;
        act(() => result.current.actions.toggleAttendance(5));

        expect(result.current.state.statusMsg.text).toBe('');
        await settle();
    });
});

describe('a refusal that came without a sentence is still said in Ukrainian', () => {
    const LATIN = /[A-Za-z]{3,}/;

    it('for a mark', async () => {
        vi.spyOn(foremanApi, 'updateAttendance').mockRejectedValue(PROXY);
        const { result } = await openBook();
        act(() => result.current.actions.toggleAttendance(5));
        await waitFor(() => expect(result.current.state.statusMsg.type).toBe('error'));
        expect(result.current.state.statusMsg.text).not.toMatch(LATIN);
    });

    it('for the recall of a handed-in shift', async () => {
        vi.spyOn(foremanApi, 'reopenShift').mockRejectedValue(PROXY);
        const { result } = await openBook('closed');
        act(() => result.current.actions.toggleAttendance(5));
        await waitFor(() => expect(result.current.state.statusMsg.type).toBe('error'));
        expect(result.current.state.statusMsg.text).not.toMatch(LATIN);
    });

    it('for «Зберегти зміну»', async () => {
        vi.spyOn(foremanApi, 'syncShift').mockRejectedValue(new ApiError(413, {}));
        const { result } = await openBook();
        await act(() => result.current.actions.executeCloseShift());
        expect(result.current.state.statusMsg.type).toBe('error');
        expect(result.current.state.statusMsg.text).not.toMatch(LATIN);
    });

    it('for the archive', async () => {
        vi.spyOn(foremanApi, 'archiveWorker').mockRejectedValue(PROXY);
        const { result } = await openBook();
        await act(() => result.current.actions.archiveWorker(5, 'dismissed'));
        expect(result.current.state.statusMsg.type).toBe('error');
        expect(result.current.state.statusMsg.text).not.toMatch(LATIN);
    });

    it('for a state given to several people at once', async () => {
        vi.spyOn(foremanApi, 'updateAttendance').mockRejectedValue(PROXY);
        const { result } = await openBook();
        let refused: string | null = null;
        await act(async () => {
            const outcome = await result.current.actions.applyToMany([5], {
                kind: 'present',
                hours: 8,
                minutes: 0,
            });
            refused = outcome.refused;
        });
        expect(refused).toMatch(/[а-яі]/i);
        expect(refused).not.toMatch(LATIN);
    });
});

describe('«Зберегти зміну» while it runs, and when nothing could keep the report', () => {
    it('is ordinary progress, not a warning', async () => {
        let answer = (): void => {};
        vi.spyOn(foremanApi, 'syncShift').mockReturnValue(
            new Promise((resolve) => {
                answer = () => resolve({ status: 'success' });
            }),
        );
        const { result } = await openBook();
        act(() => void result.current.actions.executeCloseShift());
        expect(result.current.state.statusMsg).toEqual({ text: 'Збереження…', type: '' });
        await act(async () => {
            answer();
            await Promise.resolve();
        });
    });

    it('says that the report is nowhere but on this page, and not to leave it', async () => {
        vi.spyOn(foremanApi, 'syncShift').mockRejectedValue(new NetworkError(NOT_SENT_OFFLINE));
        vi.mocked(idb.update).mockRejectedValueOnce(new Error('QuotaExceededError'));
        const { result } = await openBook();

        await act(() => result.current.actions.executeCloseShift());

        expect(result.current.state.statusMsg.type).toBe('error');
        expect(result.current.state.statusMsg.text).toMatch(/^Звіт не збережено/);
        expect(result.current.state.statusMsg.text).toContain('Не закривайте сторінку');
        expect(result.current.state.shiftStatus).toBe('draft');
    });
});

describe('a line about one book does not outlive it', () => {
    it('is not said over the next day’s shift', async () => {
        const refusal = 'Зміну вже вивантажено у звіт - повторне закриття неможливе';
        vi.spyOn(foremanApi, 'syncShift').mockRejectedValue(new ApiError(409, { detail: refusal }));
        const { result } = await openBook();
        await act(() => result.current.actions.executeCloseShift());
        expect(result.current.state.statusMsg.text).toBe(refusal);

        vi.mocked(foremanApi.getCurrentShift).mockResolvedValue(book({ shift_id: 43 }));
        await act(() => queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() }));

        await waitFor(() => expect(result.current.state.currentShiftId).toBe(43));
        expect(result.current.state.statusMsg.text).toBe('');
    });

    it('says nothing over a book that did load when only a later refresh failed', async () => {
        const { result } = await openBook();
        vi.mocked(foremanApi.getCurrentShift).mockRejectedValue(new NetworkError('x'));

        await act(() => queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() }));
        // The hook hears of the failure a tick after the query does.
        await settle();

        expect(queryClient.getQueryState(foremanKeys.currentShift())?.status).toBe('error');
        expect(result.current.state.attendance[5]).toBeDefined();
        expect(result.current.state.statusMsg.text).toBe('');
    });
});
