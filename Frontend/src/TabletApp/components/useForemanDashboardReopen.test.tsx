/**
 * Editing attendance on a shift that has already been submitted.
 *
 * The server freezes a `closed` or `exported` shift against its own foreman
 * (assert_can_edit_shift), so the write came back 409 and the mutation quietly
 * refetched — the switch sprang back with no explanation at all. A foreman
 * submitted his report, then could not mark the director absent and had no way
 * to find out why (owner report, 19.08.2026). The way out was one button away
 * the whole time; these tests pin that it is now offered at the moment it is
 * wanted, and that declining leaves the shift alone.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import { act } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { foremanKeys } from '@/api/queryKeys';
import { useForemanDashboard } from './useForemanDashboard';

const updateAttendance = vi.fn();
const updateAttendanceAsync = vi.fn().mockResolvedValue({ status: 'success' });
const reopenShift = vi.fn().mockResolvedValue({ status: 'success' });
let shiftStatus = 'draft';
let confirmAnswer = true;

function currentShift() {
    return {
        shift_id: 42,
        shift_status: shiftStatus,
        attendances: [
            { worker_id: 5, is_present: true, hours: 9, minutes: 0, absence_reason: null },
        ],
        others_comments: [],
    };
}

vi.mock('@/features/foreman/api/foremanQueries', () => ({
    useWorkersQuery: () => ({ data: [{ id: 5, full_name: 'Петренко Іван' }] }),
    useCurrentShiftQuery: () => ({ data: currentShift(), isError: false }),
    useShiftDayQuery: () => ({ data: undefined }),
}));

vi.mock('@/features/foreman/api/foremanMutations', () => ({
    useUpdateAttendanceMutation: () => ({
        mutate: updateAttendance,
        mutateAsync: updateAttendanceAsync,
    }),
    useClearAttendanceMutation: () => ({ mutate: vi.fn() }),
    useMarkEverybodyPresentMutation: () => ({ mutate: vi.fn() }),
    useSyncShiftMutation: () => ({ mutateAsync: vi.fn() }),
    useArchiveWorkerMutation: () => ({ mutateAsync: vi.fn() }),
    useReopenShiftMutation: () => ({ mutateAsync: reopenShift }),
}));

// The dialog itself is not under test — only whether it is asked and what is
// done with the answer.
vi.mock('@/components/ui', () => ({ useConfirm: () => () => Promise.resolve(confirmAnswer) }));

vi.mock('idb-keyval', () => ({ get: vi.fn().mockResolvedValue(null), set: vi.fn() }));

function renderDashboardHook() {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    // Seeded, not just returned from the mocked query hook: the optimistic
    // update writes THROUGH the cache and gives up when it finds nothing there,
    // so without this no mark is ever computed and nothing is sent.
    queryClient.setQueryData(foremanKeys.currentShift(), currentShift());
    return renderHook(() => useForemanDashboard({ foremanCode: 'F1' }), {
        wrapper: ({ children }) => (
            <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
        ),
    });
}

beforeEach(() => {
    vi.clearAllMocks();
    reopenShift.mockResolvedValue({ status: 'success' });
    updateAttendanceAsync.mockResolvedValue({ status: 'success' });
    shiftStatus = 'draft';
    confirmAnswer = true;
});

describe('marking attendance after the report went in', () => {
    it('writes straight through while the shift is still a draft', async () => {
        const { result } = renderDashboardHook();

        act(() => result.current.actions.toggleAttendance(5));

        await waitFor(() => expect(updateAttendance).toHaveBeenCalledTimes(1));
        expect(reopenShift).not.toHaveBeenCalled();
    });

    it('recalls the submitted shift, then applies the mark', async () => {
        shiftStatus = 'closed';
        const { result } = renderDashboardHook();

        act(() => result.current.actions.toggleAttendance(5));

        await waitFor(() => expect(reopenShift).toHaveBeenCalledWith(42));
        // The order is the point: writing first would answer 409 and lose the mark.
        await waitFor(() => expect(updateAttendance).toHaveBeenCalledTimes(1));
    });

    it('offers the same way out of an exported shift', async () => {
        shiftStatus = 'exported';
        const { result } = renderDashboardHook();

        act(() => result.current.actions.toggleAttendance(5));

        await waitFor(() => expect(reopenShift).toHaveBeenCalledWith(42));
    });

    it('leaves the report alone when the foreman says no', async () => {
        shiftStatus = 'closed';
        confirmAnswer = false;
        const { result } = renderDashboardHook();

        act(() => result.current.actions.toggleAttendance(5));

        await waitFor(() => expect(reopenShift).not.toHaveBeenCalled());
        expect(updateAttendance).not.toHaveBeenCalled();
    });

    it('does not write the mark when the recall itself fails', async () => {
        shiftStatus = 'closed';
        reopenShift.mockRejectedValue(new Error('Зміну вже вивантажено у звіт'));
        const { result } = renderDashboardHook();

        act(() => result.current.actions.toggleAttendance(5));

        await waitFor(() => expect(reopenShift).toHaveBeenCalled());
        expect(updateAttendance).not.toHaveBeenCalled();
    });
});

/**
 * «Застосувати до N людей» («Р-27» pass 2): one state for everybody ticked,
 * and the popup is told the truth about each write (invariant 29).
 */
describe('one state for everybody ticked', () => {
    it('writes each person by the single-mark route and reports nothing refused', async () => {
        const { result } = renderDashboardHook();

        let outcome: { refused: string | null } | undefined;
        await act(async () => {
            outcome = await result.current.actions.applyToMany([5], {
                kind: 'absent',
                reason: 'sick',
            });
        });

        expect(updateAttendanceAsync).toHaveBeenCalledWith(
            expect.objectContaining({
                shiftId: 42,
                workerId: 5,
                isPresent: false,
                hours: 0,
                absenceReason: 'sick',
            }),
        );
        expect(outcome).toEqual({ refused: null });
    });

    it('hands back the server\u2019s own words when a write is refused', async () => {
        updateAttendanceAsync.mockRejectedValue(
            new ApiError(409, { detail: 'Зміну закрито керівництвом' }),
        );
        const { result } = renderDashboardHook();

        let outcome: { refused: string | null } | undefined;
        await act(async () => {
            outcome = await result.current.actions.applyToMany([5], {
                kind: 'present',
                hours: 8,
                minutes: 30,
            });
        });

        expect(outcome?.refused).toBe('Зміну закрито керівництвом');
    });

    it('keeps a write that never reached the server, as a single mark does offline', async () => {
        updateAttendanceAsync.mockRejectedValue(new TypeError('Failed to fetch'));
        const { result } = renderDashboardHook();

        let outcome: { refused: string | null } | undefined;
        await act(async () => {
            outcome = await result.current.actions.applyToMany([5], {
                kind: 'present',
                hours: 8,
                minutes: 30,
            });
        });

        // Not a refusal: the optimistic mark stays in the cache and rides out
        // with the shift close, so the popup may close.
        expect(updateAttendanceAsync).toHaveBeenCalledTimes(1);
        expect(outcome).toEqual({ refused: null });
    });

    it('writes nothing to a handed-in shift and says why', async () => {
        shiftStatus = 'closed';
        const { result } = renderDashboardHook();

        let outcome: { refused: string | null } | undefined;
        await act(async () => {
            outcome = await result.current.actions.applyToMany([5], { kind: 'clear' });
        });

        expect(outcome?.refused).toBe('Зміну вже здано - спершу відкличте звіт');
        expect(updateAttendanceAsync).not.toHaveBeenCalled();
    });
});
