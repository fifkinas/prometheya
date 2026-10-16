/**
 * A present person is never stored for no hours by accident («Р-7»).
 *
 * The owner's report, 20.09.2026: «отмечаешь присутствующим, а сохраняется 0».
 * Two paths did exactly that, and neither went through the switch — which is
 * why the switch's own nine-hour seed looked like it covered the ground.
 *
 * - **An emptied field on blur wrote 0.** The foreman clears the hours to type
 *   a new number, is called away, taps elsewhere: present, nought hours, switch
 *   still on, nothing on screen saying a number had been decided for him.
 * - **A value with no digits in it became 0.** `parseInt('') || 0` — so a stray
 *   letter, a pasted dash or a half-typed entry was a worked day worth nothing.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { foremanKeys } from '@/api/queryKeys';
import { useForemanStore } from '@/store/useForemanStore';
import { useForemanDashboard } from './useForemanDashboard';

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
            id: 7,
            full_name: 'Невідмічений Тарас',
            unique_code: 'W7',
            system_role: 'worker',
            spec_order: 2,
        },
    ],
    shift: {
        status: 'success',
        shift_id: 42,
        shift_status: 'draft' as const,
        attendances: [
            { worker_id: 5, is_present: true, hours: 7, minutes: 0, absence_reason: null },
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

vi.mock('@/components/ui', () => ({ useConfirm: () => () => Promise.resolve(true) }));
vi.mock('idb-keyval', () => ({ get: vi.fn().mockResolvedValue(null), set: vi.fn() }));

function renderDashboardHook() {
    const queryClient = new QueryClient({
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

/** What the last mark sent to the server said about hours and presence. */
function lastSent() {
    const calls = updateAttendance.mock.calls;
    return calls[calls.length - 1]?.[0];
}

beforeEach(() => {
    vi.clearAllMocks();
    useForemanStore.setState({ showPresent: true, showAbsent: true, activeFilters: {} });
});

describe('the hours field never turns a present person into nought hours', () => {
    it('puts back the number the field last held when it is emptied', () => {
        const { result } = renderDashboardHook();

        act(() => result.current.actions.handleHoursChange(5, '8'));
        act(() => result.current.actions.handleHoursChange(5, ''));
        act(() => result.current.actions.handleHoursBlur(5));

        expect(lastSent()).toMatchObject({ workerId: 5, isPresent: true, hours: 8 });
    });

    it('falls back to the plant’s nine when nobody has typed a number at all', () => {
        const { result } = renderDashboardHook();

        act(() => result.current.actions.handleHoursChange(5, ''));
        act(() => result.current.actions.handleHoursBlur(5));

        expect(lastSent()).toMatchObject({ workerId: 5, isPresent: true, hours: 9 });
    });

    it('reads a value with no digits as an empty field, not as a zero', () => {
        const { result } = renderDashboardHook();

        act(() => result.current.actions.handleHoursChange(5, '8'));
        act(() => result.current.actions.handleHoursChange(5, 'абв'));
        act(() => result.current.actions.handleHoursBlur(5));

        // Had it read as 0 the blur would have sent 0, because a 0 is a value
        // and only an empty field is put back.
        expect(lastSent()).toMatchObject({ workerId: 5, isPresent: true, hours: 8 });
    });

    it('leaves a typed zero alone — that one somebody meant', () => {
        const { result } = renderDashboardHook();

        act(() => result.current.actions.handleHoursChange(5, '0'));
        act(() => result.current.actions.handleHoursBlur(5));

        expect(lastSent()).toMatchObject({ workerId: 5, hours: 0 });
    });

    it('caps a fat-fingered number at twenty-four rather than storing it', () => {
        const { result } = renderDashboardHook();

        act(() => result.current.actions.handleHoursChange(5, '99'));
        act(() => result.current.actions.handleHoursBlur(5));

        expect(lastSent()).toMatchObject({ workerId: 5, hours: 24 });
    });

    it('still seeds nine when an unmarked person is switched to present', () => {
        const { result } = renderDashboardHook();

        act(() => result.current.actions.toggleAttendance(7));

        expect(lastSent()).toMatchObject({ workerId: 7, isPresent: true, hours: 9 });
    });

    it('and zero hours when a present person is switched to absent', () => {
        const { result } = renderDashboardHook();

        act(() => result.current.actions.toggleAttendance(5));

        expect(lastSent()).toMatchObject({ workerId: 5, isPresent: false, hours: 0 });
    });
});
