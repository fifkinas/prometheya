/**
 * Submitting the shift when the server says no.
 *
 * `executeCloseShift` caught everything with a bare `catch`: a 409
 * «зміну вже здано», a 422, a 500 and a dead network all took the same road
 * into the offline queue. The foreman was told «Збережено локально», the shift was
 * optimistically marked closed, and the queue then replayed the same refusal
 * at the server for ever — the report was never accepted and nothing on the
 * tablet ever said so.
 *
 * The rule these tests pin: the queue is for a network that is not there. An
 * answer from the server, whatever its number, is news for the person holding
 * the tablet.
 */
import { onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, NetworkError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';
import * as idb from 'idb-keyval';
import { UNDECIDED_REFRESH_MS, useForemanDashboard } from './useForemanDashboard';

const syncShift = vi.fn();
// A mark the server took: the hook's own `onSettled` is what is under test.
interface MarkOptions {
    onSettled?: () => void;
    onError?: (error: Error) => void;
}
const updateAttendance = vi.fn((_payload: unknown, options?: MarkOptions) =>
    options?.onSettled?.(),
);
// Whether the server's book says it hands in only decided rows, and its count.
let decidedOnly = false;
let undecidedCount = 108;
// What the server's book says right now; a press that the server took turns
// it to «closed» on the next read.
let shiftStatus: 'draft' | 'closed' = 'draft';

function currentShift() {
    return {
        shift_id: 42,
        shift_status: shiftStatus,
        attendances: [
            { worker_id: 5, is_present: true, hours: 9, minutes: 0, absence_reason: null },
        ],
        others_comments: [],
        ...(decidedOnly ? { decided_only: true, undecided_count: undecidedCount } : {}),
    };
}

vi.mock('@/features/foreman/api/foremanQueries', () => ({
    useWorkersQuery: () => ({ data: [{ id: 5, full_name: 'Петренко Іван' }] }),
    useCurrentShiftQuery: () => ({ data: currentShift(), isError: false }),
    useShiftDayQuery: () => ({ data: undefined }),
}));

// The real mutation, for the one question a stub cannot answer: does React
// Query call it at all while the device says it is offline («АУ-1»)?
let realSync = false;

vi.mock('@/features/foreman/api/foremanMutations', async (importOriginal) => {
    const { useSyncShiftMutation: original } =
        await importOriginal<typeof import('@/features/foreman/api/foremanMutations')>();
    return {
        useUpdateAttendanceMutation: () => ({ mutate: updateAttendance }),
        useClearAttendanceMutation: () => ({ mutate: vi.fn() }),
        useMarkEverybodyPresentMutation: () => ({ mutate: vi.fn() }),
        useSyncShiftMutation: () => (realSync ? original() : { mutateAsync: syncShift }),
        useArchiveWorkerMutation: () => ({ mutateAsync: vi.fn() }),
        useReopenShiftMutation: () => ({ mutateAsync: vi.fn() }),
    };
});

vi.mock('@/components/ui', () => ({ useConfirm: () => () => Promise.resolve(true) }));

// The queue itself: whether anything was written to it is the whole question.
// In memory, because the close writes through `offlineShiftQueue`'s `update()`
// and what landed under the key is what is checked («СК-43»).
vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());
const idbStore = (idb as unknown as { _store: Map<string, unknown> })._store;
const queued = () => idbStore.get('pending_shifts');

function renderDashboardHook() {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    queryClient.setQueryData(foremanKeys.currentShift(), currentShift());
    const rendered = renderHook(() => useForemanDashboard({ foremanCode: 'F1' }), {
        wrapper: ({ children }) => (
            <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
        ),
    });
    return { ...rendered, queryClient };
}

/** What the cache says about the shift — the thing the optimism used to lie about. */
const cachedStatus = (queryClient: QueryClient) =>
    queryClient.getQueryData<{ shift_status: string }>(foremanKeys.currentShift())?.shift_status;

beforeEach(() => {
    vi.clearAllMocks();
    idbStore.clear();
    shiftStatus = 'draft';
    decidedOnly = false;
    undecidedCount = 108;
    realSync = false;
    syncShift.mockResolvedValue({ status: 'success' });
});
afterEach(() => onlineManager.setOnline(true));

describe('a report the server refused is not reported as submitted', () => {
    it("repeats the refusal in the server's own words", async () => {
        syncShift.mockRejectedValue(new ApiError(409, { detail: 'Зміну вже здано' }));
        const { result, queryClient } = renderDashboardHook();

        await act(() => result.current.actions.executeCloseShift());

        expect(result.current.state.statusMsg).toEqual({
            text: 'Зміну вже здано',
            type: 'error',
        });
        expect(queued()).toBeUndefined();
        expect(cachedStatus(queryClient)).toBe('draft');
    });

    it('asks for another attempt when the server broke rather than refused', async () => {
        // A 500 says nothing a foreman can act on, so he is told the one thing
        // he can do about it. It still does not go into the queue: replaying it
        // would only produce the same 500.
        syncShift.mockRejectedValue(new ApiError(500, { detail: 'Internal Server Error' }));
        const { result, queryClient } = renderDashboardHook();

        await act(() => result.current.actions.executeCloseShift());

        expect(result.current.state.statusMsg).toEqual({
            text: 'Сервер не відповів. Спробуйте здати звіт ще раз.',
            type: 'error',
        });
        expect(queued()).toBeUndefined();
        expect(cachedStatus(queryClient)).toBe('draft');
    });
});

describe('a report that never reached the server is kept', () => {
    it('goes into the queue and says so', async () => {
        // What `fetch` throws when there is no network: not an ApiError,
        // because there was no answer to build one from.
        syncShift.mockRejectedValue(new TypeError('Failed to fetch'));
        const { result, queryClient } = renderDashboardHook();

        await act(() => result.current.actions.executeCloseShift());

        await waitFor(() =>
            expect(queued()).toEqual([expect.objectContaining({ foreman_code: 'F1' })]),
        );
        expect(vi.mocked(idb.update)).toHaveBeenCalledTimes(1);
        expect(vi.mocked(idb.set)).not.toHaveBeenCalled();
        expect(result.current.state.statusMsg).toEqual({
            text: 'Немає мережі: звіт збережено на цьому пристрої',
            type: 'warning',
        });
        expect(cachedStatus(queryClient)).toBe('closed');
    });

    it('keeps what is already waiting there', async () => {
        idbStore.set('pending_shifts', [{ foreman_code: 'F0' }]);
        syncShift.mockRejectedValue(new TypeError('Failed to fetch'));
        const { result } = renderDashboardHook();

        await act(() => result.current.actions.executeCloseShift());

        await waitFor(() =>
            expect(queued()).toEqual([
                { foreman_code: 'F0' },
                expect.objectContaining({ foreman_code: 'F1' }),
            ]),
        );
    });

    it('is queued while the device itself is offline, and not sent twice when the link is back («АУ-1»)', async () => {
        realSync = true;
        const send = vi
            .spyOn(foremanApi, 'syncShift')
            .mockRejectedValue(new NetworkError("Немає зв'язку із сервером"));
        const { result, queryClient } = renderDashboardHook();
        onlineManager.setOnline(false);

        act(() => void result.current.actions.executeCloseShift());

        await waitFor(() =>
            expect(queued()).toEqual([expect.objectContaining({ foreman_code: 'F1' })]),
        );
        await waitFor(() =>
            expect(result.current.state.statusMsg.text).toBe(
                'Немає мережі: звіт збережено на цьому пристрої',
            ),
        );
        expect(cachedStatus(queryClient)).toBe('closed');
        // The queue sends it from here; nothing of the press itself is left over.
        await act(async () => {
            onlineManager.setOnline(true);
            await queryClient.resumePausedMutations();
        });
        expect(send).toHaveBeenCalledTimes(1);
    });
});

describe('a report the server took', () => {
    it('is confirmed, and nothing is queued', async () => {
        const { result } = renderDashboardHook();

        await act(() => result.current.actions.executeCloseShift());

        expect(syncShift).toHaveBeenCalledTimes(1);
        expect(result.current.state.statusMsg).toEqual({
            text: 'Успішно збережено!',
            type: 'success',
        });
        expect(queued()).toBeUndefined();
    });
});

// «ДФ-3» C2 (P-154): a supervisor's book is told what went in and what did not.
describe('a book that hands in only decided rows', () => {
    const SENTENCE = 'Зміну здано: відміток - 2. Типових рядків, які не пішли у звіт, - 108.';

    it('says the server’s two numbers, and keeps them while the shift is handed in', async () => {
        syncShift.mockResolvedValue({ status: 'success', handed_in: 2, left_out: 108 });
        const { result, rerender } = renderDashboardHook();

        await act(() => result.current.actions.executeCloseShift());

        expect(result.current.state.statusMsg).toEqual({ text: SENTENCE, type: 'success' });
        shiftStatus = 'closed';
        rerender();
        expect(result.current.state.handInSummary).toBe(SENTENCE);
        // Recalled into a draft: the answer belonged to the press, not the day.
        shiftStatus = 'draft';
        rerender();
        expect(result.current.state.handInSummary).toBeNull();
    });

    it('says the usual sentence and keeps nothing for a foreman’s book', async () => {
        const { result, rerender } = renderDashboardHook();

        await act(() => result.current.actions.executeCloseShift());

        expect(result.current.state.statusMsg.text).toBe('Успішно збережено!');
        shiftStatus = 'closed';
        rerender();
        expect(result.current.state.handInSummary).toBeNull();
    });

    it('keeps nothing when the press only reached the device', async () => {
        syncShift.mockRejectedValue(new TypeError('Failed to fetch'));
        const { result, rerender } = renderDashboardHook();

        await act(() => result.current.actions.executeCloseShift());

        shiftStatus = 'closed';
        rerender();
        expect(result.current.state.handInSummary).toBeNull();
    });

    it('drops the last answer once the book is recalled, so an offline press shows no numbers', async () => {
        syncShift.mockResolvedValue({ status: 'success', handed_in: 2, left_out: 108 });
        const { result, rerender } = renderDashboardHook();
        await act(() => result.current.actions.executeCloseShift());
        shiftStatus = 'closed';
        rerender();
        expect(result.current.state.handInSummary).toBe(SENTENCE);

        shiftStatus = 'draft';
        rerender();
        syncShift.mockRejectedValue(new TypeError('Failed to fetch'));
        await act(() => result.current.actions.executeCloseShift());
        shiftStatus = 'closed';
        rerender();

        expect(result.current.state.handInSummary).toBeNull();
    });
});

describe('the count of untouched people follows the marks', () => {
    afterEach(() => vi.useRealTimers());

    it('asks the server again once the taps on a supervisor’s book go quiet', () => {
        decidedOnly = true;
        const { result, rerender, queryClient } = renderDashboardHook();
        expect(result.current.state.undecidedCount).toBe(108);
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
        vi.useFakeTimers();

        act(() => result.current.actions.toggleAttendance(5));
        act(() => result.current.actions.toggleAttendance(5));
        act(() => {
            vi.advanceTimersByTime(UNDECIDED_REFRESH_MS - 1);
        });
        expect(invalidate).not.toHaveBeenCalled();
        act(() => {
            vi.advanceTimersByTime(1);
        });

        // One refetch for the run of taps, and the new count is what is read.
        expect(invalidate).toHaveBeenCalledTimes(1);
        expect(invalidate).toHaveBeenCalledWith({ queryKey: foremanKeys.currentShift() });
        undecidedCount = 107;
        rerender();
        expect(result.current.state.undecidedCount).toBe(107);
    });

    it('leaves a foreman’s marks on their old path', () => {
        const { result, queryClient } = renderDashboardHook();
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
        vi.useFakeTimers();

        act(() => result.current.actions.toggleAttendance(5));
        act(() => {
            vi.advanceTimersByTime(UNDECIDED_REFRESH_MS * 3);
        });

        expect(updateAttendance).toHaveBeenCalledTimes(1);
        expect(updateAttendance.mock.calls[0]?.[1]).not.toHaveProperty('onSettled');
        expect(invalidate).not.toHaveBeenCalled();
    });
});

// «АУ-1»: the save bar draws these lines now, so one that outlives its press
// is a wrong statement on the screen.
describe('a line about a mark lives as long as it is true («АУ-1»)', () => {
    const LOCKED = 'Відмітку закріпило керівництво - змінити не можна';
    const refuseNextMark = () =>
        updateAttendance.mockImplementationOnce((_payload, options) =>
            options?.onError?.(new ApiError(409, { detail: LOCKED })),
        );

    it('goes with the next tap', () => {
        const { result } = renderDashboardHook();
        refuseNextMark();
        act(() => result.current.actions.toggleAttendance(5));
        expect(result.current.state.statusMsg.text).toBe(LOCKED);

        act(() => result.current.actions.toggleAttendance(5));

        expect(result.current.state.statusMsg.text).toBe('');
    });

    it('does not take the answer of «Зберегти зміну» with it', async () => {
        syncShift.mockRejectedValue(new ApiError(500, { detail: 'Internal Server Error' }));
        const { result } = renderDashboardHook();
        await act(() => result.current.actions.executeCloseShift());

        act(() => result.current.actions.toggleAttendance(5));

        expect(result.current.state.statusMsg.text).toBe(
            'Сервер не відповів. Спробуйте здати звіт ще раз.',
        );
    });

    it('goes once the shift is recalled, together with the refusal of the last close', async () => {
        shiftStatus = 'closed';
        syncShift.mockRejectedValue(new ApiError(409, { detail: 'Зміну вже здано' }));
        const { result, rerender } = renderDashboardHook();
        await act(() => result.current.actions.executeCloseShift());
        expect(result.current.state.statusMsg.text).toBe('Зміну вже здано');

        shiftStatus = 'draft';
        rerender();

        expect(result.current.state.statusMsg.text).toBe('');
    });
});
