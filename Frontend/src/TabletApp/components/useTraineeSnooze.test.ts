import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { TraineePromotion } from '@/api/foreman.api';

import { SNOOZE_MS, isSnoozed, useTraineeSnooze, withSnooze } from './useTraineeSnooze';

function question(id: number): TraineePromotion {
    return {
        id,
        worker_id: id,
        worker_name: `Стажер ${id}`,
        spec_code: 'trial_solderer',
        spec_label: 'Стажер паяльник',
        qualifying_days: 5,
        ended_on: '2026-09-20',
        choices: [],
    };
}

describe('the snooze map («Р-17»)', () => {
    it('keeps a closed question away for exactly an hour', () => {
        const map = withSnooze({}, [7], 1_000);

        expect(isSnoozed(map, 7, 1_000 + SNOOZE_MS - 1)).toBe(true);
        expect(isSnoozed(map, 7, 1_000 + SNOOZE_MS)).toBe(false);
        expect(isSnoozed(map, 8, 1_000)).toBe(false);
    });

    it('drops the entries whose hour has passed', () => {
        const map = withSnooze({ '3': 500 }, [7], 1_000);

        expect(Object.keys(map)).toEqual(['7']);
    });
});

describe('useTraineeSnooze', () => {
    beforeEach(() => {
        window.sessionStorage.clear();
        vi.useFakeTimers();
    });
    afterEach(() => {
        vi.useRealTimers();
    });

    it('hides every question on the list when closed, and brings them back after an hour', () => {
        const list = [question(1), question(2)];
        const { result } = renderHook(() => useTraineeSnooze(list));
        expect(result.current.waiting).toHaveLength(2);

        act(() => result.current.snoozeAll());
        expect(result.current.waiting).toHaveLength(0);

        act(() => {
            vi.advanceTimersByTime(SNOOZE_MS + 60_000);
        });
        expect(result.current.waiting.map((p) => p.id)).toEqual([1, 2]);
    });

    it('shows a question that arrives after the close at once', () => {
        let list = [question(1)];
        const { result, rerender } = renderHook(() => useTraineeSnooze(list));
        act(() => result.current.snoozeAll());

        list = [question(1), question(9)];
        rerender();

        expect(result.current.waiting.map((p) => p.id)).toEqual([9]);
    });

    it('survives a reload inside the hour', () => {
        const list = [question(4)];
        const first = renderHook(() => useTraineeSnooze(list));
        act(() => first.result.current.snoozeAll());
        first.unmount();

        const second = renderHook(() => useTraineeSnooze(list));

        expect(second.result.current.waiting).toHaveLength(0);
    });
});
