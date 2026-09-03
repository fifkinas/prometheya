import { useQuery } from '@tanstack/react-query';

import { statsApi, type WorkerStats } from '@/api/stats.api';
import { statsKeys } from '@/api/queryKeys';

/**
 * The counters on a worker's own phone, as of one day.
 *
 * Was a hand-rolled fetch inside useEffect with its own loading flag and a
 * `fetchStats` callback the print modal had to remember to call. React Query
 * already tracks that: printing invalidates the key and the number updates.
 *
 * The day is part of the key rather than a filter applied after the fetch, so
 * «Дані за день» refetches in place — the cabinet never reloads, and the day
 * survives a tab switch because the state lives above the panels.
 */
export function useStats(workerNumber: string, date: string) {
    const { data: stats = null, refetch } = useQuery<WorkerStats>({
        queryKey: statsKeys.worker(workerNumber, date),
        queryFn: () => statsApi.getWorkerStats(workerNumber, date),
        enabled: Boolean(workerNumber),
    });

    return { stats, fetchStats: refetch };
}
