/**
 * «Вкладки оставить» — the owner, 22.08.2026, answering what to do about the
 * «Присутні / Відсутні» tabs. Keeping them means a marked row belongs on the
 * other tab, so the instant a switch was flipped the row vanished from under
 * the finger that had flipped it, and the foreman was left looking at a list
 * with no confirmation of what he had just decided.
 *
 * The fix is a delay, not a second rule: for LINGER_MS the row is judged by the
 * tab it was marked FROM, highlighted where it stands, and then it moves. The
 * counters do not wait — the number is right immediately and the row catches
 * up. These tests pin both halves.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { foremanKeys } from '@/api/queryKeys';
import { useForemanStore } from '@/store/useForemanStore';
import { LINGER_MS, useForemanDashboard } from './useForemanDashboard';

/**
 * Hoisted so the mock factory below can see them — `vi.mock` is lifted above
 * every ordinary `const` in the file.
 *
 * The queries themselves are NOT mocked, unlike the neighbouring dashboard
 * tests: what is under test here is state derived from the React Query cache,
 * and a hand-written stub that ignores the cache would answer with the fixture
 * for ever and pass on nothing. Only the network is replaced.
 */
const fixtures = vi.hoisted(() => ({
    workers: [
        {
            id: 5,
            full_name: 'Присутній Петро',
            unique_code: 'W5',
            system_role: 'worker',
            spec_order: 1,
        },
        {
            id: 6,
            full_name: 'Відсутній Іван',
            unique_code: 'W6',
            system_role: 'worker',
            spec_order: 2,
        },
    ],
    shift: {
        status: 'success',
        shift_id: 42,
        shift_status: 'draft' as const,
        attendances: [
            { worker_id: 5, is_present: true, hours: 9, minutes: 0, absence_reason: null },
            { worker_id: 6, is_present: false, hours: 0, minutes: 0, absence_reason: 'sick' },
        ],
        others_comments: [],
        work_logs: [],
    },
}));

vi.mock('@/api/foreman.api', () => ({
    foremanApi: {
        getWorkers: () => Promise.resolve(fixtures.workers),
        getCurrentShift: () => Promise.resolve(fixtures.shift),
    },
}));

const updateAttendance = vi.fn();

vi.mock('@/features/foreman/api/foremanMutations', () => ({
    useUpdateAttendanceMutation: () => ({ mutate: updateAttendance }),
    useClearAttendanceMutation: () => ({ mutate: vi.fn() }),
    useMarkEverybodyPresentMutation: () => ({ mutate: vi.fn() }),
    useSyncShiftMutation: () => ({ mutateAsync: vi.fn() }),
    useArchiveWorkerMutation: () => ({ mutateAsync: vi.fn() }),
    useReopenShiftMutation: () => ({ mutateAsync: vi.fn() }),
}));

// The dialog is not under test, and importing the real one pulls the whole
// component library into a hook test.
vi.mock('@/components/ui', () => ({ useConfirm: () => () => Promise.resolve(true) }));
vi.mock('idb-keyval', () => ({ get: vi.fn().mockResolvedValue(null), set: vi.fn() }));

function renderDashboardHook() {
    const queryClient = new QueryClient({
        // Seeded and frozen: a refetch would land on top of the optimistic
        // write and undo the very state these tests are about. Nothing here
        // waits on the network, so nothing here is async.
        defaultOptions: {
            queries: { retry: false, staleTime: Infinity, refetchOnMount: false },
        },
    });
    queryClient.setQueryData(foremanKeys.workers(), fixtures.workers);
    queryClient.setQueryData(foremanKeys.currentShift(), fixtures.shift);
    return renderHook(() => useForemanDashboard({ foremanCode: 'F1' }), {
        wrapper: ({ children }) => (
            <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
        ),
    });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    // One tab at a time, which is the whole point of the tabs: with both on,
    // nothing ever moves anywhere and the test would pass on nothing.
    useForemanStore.setState({ showPresent: true, showAbsent: false, activeFilters: {} });
});

afterEach(() => {
    vi.useRealTimers();
    useForemanStore.setState({ showPresent: true, showAbsent: true });
});

interface Rendered {
    current: ReturnType<typeof useForemanDashboard>;
}
const idsOf = (result: Rendered) => result.current.computed.filteredWorkers.map((w) => w.id);

describe('a just-marked row is highlighted where it stands', () => {
    it('holds its place on the tab it was marked from', () => {
        const { result } = renderDashboardHook();
        expect(idsOf(result)).toEqual([5]);

        act(() => result.current.actions.toggleAttendance(5));

        expect(idsOf(result)).toEqual([5]);
        expect(result.current.computed.justMarked).toEqual([5]);
    });

    it('and moves to the other tab once the moment is over', () => {
        const { result } = renderDashboardHook();
        act(() => result.current.actions.toggleAttendance(5));

        act(() => {
            vi.advanceTimersByTime(LINGER_MS);
        });

        expect(idsOf(result)).toEqual([]);
        expect(result.current.computed.justMarked).toEqual([]);
    });

    it('a second tap inside the window restarts the clock', () => {
        // Two taps in a second are one decision being made. The row must not
        // be released halfway through it, and it must not hop tabs either —
        // the tab it is judged by stays the one it started on.
        const { result } = renderDashboardHook();
        act(() => result.current.actions.toggleAttendance(5));
        act(() => {
            vi.advanceTimersByTime(LINGER_MS - 200);
        });
        act(() => result.current.actions.toggleAttendance(5));

        // Past the FIRST timer's deadline, and still held.
        act(() => {
            vi.advanceTimersByTime(LINGER_MS - 200);
        });
        expect(result.current.computed.justMarked).toEqual([5]);

        act(() => {
            vi.advanceTimersByTime(200);
        });
        expect(result.current.computed.justMarked).toEqual([]);
    });

    it('the reason modal is the same door and behaves the same way', () => {
        const { result } = renderDashboardHook();

        act(() => result.current.actions.setAbsenceReasonLocally(5, 'sick'));

        expect(idsOf(result)).toEqual([5]);
        act(() => {
            vi.advanceTimersByTime(LINGER_MS);
        });
        expect(idsOf(result)).toEqual([]);
    });

    it('nobody else is moved by somebody else being marked', () => {
        // The complaint this whole batch answers, restated at the one place
        // where a row IS allowed to move eventually: only the marked row.
        useForemanStore.setState({ showPresent: true, showAbsent: true });
        const { result } = renderDashboardHook();
        const before = idsOf(result);

        act(() => result.current.actions.toggleAttendance(5));
        act(() => {
            vi.advanceTimersByTime(LINGER_MS);
        });

        expect(idsOf(result)).toEqual(before);
    });
});

describe('the tab counters do not wait for the row', () => {
    it('are right the instant the switch is flipped', () => {
        const { result } = renderDashboardHook();
        expect(result.current.computed.tabCounts).toEqual({ present: 1, absent: 1 });

        act(() => result.current.actions.toggleAttendance(5));

        // The row is still on «Присутні» for a moment; the figure is not.
        expect(result.current.computed.tabCounts).toEqual({ present: 0, absent: 2 });
        expect(idsOf(result)).toEqual([5]);
    });
});
