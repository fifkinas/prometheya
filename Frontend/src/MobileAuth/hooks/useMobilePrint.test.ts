import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { staffApi } from '@/api/staff.api';
import { useMobilePrint } from './useMobilePrint';

vi.mock('@/api/staff.api', () => ({
    staffApi: { printWorkerLabels: vi.fn() },
}));

/**
 * Printing for somebody else, from the phone («Л-1»).
 *
 * The self path fills the four answers one screen at a time and reads them
 * back out of state. The cabinet's «Друк за працівника» has all four before
 * the dialog opens — and a `setState` followed by a read of the same state on
 * the next line is two different values, which is how three of the four used
 * to go out stale.
 */

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(staffApi.printWorkerLabels).mockResolvedValue({
        status: 'success',
        message: 'Відправлено на принтер для Шевчук Андрій!',
    });
});

describe('printing for a named person', () => {
    it('sends all four answers, not the state they had a moment ago', async () => {
        const onSuccess = vi.fn();
        const { result } = renderHook(() => useMobilePrint(onSuccess));

        act(() => {
            result.current.printFor({
                targetWorkerCode: '031',
                targetName: 'Шевчук Андрій',
                printRole: 'welder',
                amount: 12,
                startFrom: 40,
            });
        });

        await waitFor(() => expect(result.current.printStep).toBe('RESULT'));
        expect(staffApi.printWorkerLabels).toHaveBeenCalledWith('031', 'welder', 12, 40);
        expect(result.current.targetWorkerName).toBe('Шевчук Андрій');
        expect(result.current.printResultMsg).toBe('Відправлено на принтер для Шевчук Андрій!');
        expect(result.current.printFailed).toBe(false);
        // The dialog opens straight at the printing step: the role and the run
        // were answered on the screen that called this.
        expect(result.current.isPrintModalOpen).toBe(true);
        expect(onSuccess).toHaveBeenCalledTimes(1);
    });

    it('holds a refusal until it is read, and drops the run with it', async () => {
        vi.mocked(staffApi.printWorkerLabels).mockRejectedValue(
            new Error('Іваненко Олена не з вашої ділянки — етикетки для нього друкує бригадир.'),
        );
        const { result } = renderHook(() => useMobilePrint(vi.fn()));

        act(() => {
            result.current.printFor({
                targetWorkerCode: '027',
                targetName: 'Іваненко Олена',
                printRole: 'solderer',
                amount: 12,
                startFrom: 40,
            });
        });

        await waitFor(() => expect(result.current.printFailed).toBe(true));
        expect(result.current.printResultMsg).toContain('не з вашої ділянки');
        // A number pad repairs neither a right nor a roster, so the sentence
        // is not replaced three seconds later by the screen that invites the
        // same refusal again.
        expect(result.current.printStep).toBe('RESULT');
        expect(result.current.printAmount).toBe('1');
        expect(result.current.printStartFrom).toBe('1');
    });

    it('forgets the person once the dialog is closed', async () => {
        const { result } = renderHook(() => useMobilePrint(vi.fn()));

        act(() => {
            result.current.printFor({
                targetWorkerCode: '031',
                targetName: 'Шевчук Андрій',
                printRole: 'welder',
                amount: 2,
                startFrom: 1,
            });
        });
        await waitFor(() => expect(result.current.printStep).toBe('RESULT'));

        act(() => result.current.resetAndClose());

        expect(result.current.targetWorkerCode).toBeNull();
        expect(result.current.targetWorkerName).toBeNull();
        expect(result.current.printFailed).toBe(false);
        expect(result.current.printStep).toBe('ROLE');
    });
});

describe('printing for oneself', () => {
    it('reads the four answers the dialog’s own steps left behind', async () => {
        const { result } = renderHook(() => useMobilePrint(vi.fn()));

        act(() => {
            result.current.setPrintRole('solderer');
            result.current.setPrintAmount('7');
            result.current.setPrintStartFrom('3');
        });
        await act(async () => {
            await result.current.executePrint();
        });

        // `null` is what the backend reads as «the code in the session cookie».
        expect(staffApi.printWorkerLabels).toHaveBeenCalledWith(null, 'solderer', 7, 3);
    });

    it('does nothing at all until a series has been chosen', async () => {
        const { result } = renderHook(() => useMobilePrint(vi.fn()));

        await act(async () => {
            await result.current.executePrint();
        });

        expect(staffApi.printWorkerLabels).not.toHaveBeenCalled();
        expect(result.current.printStep).toBe('ROLE');
    });
});
