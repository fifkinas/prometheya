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
 *
 * The refusal is handed back alongside the counters (invariant 29). The hook
 * used to return `stats` and nothing else, so a 422 «Цей день ще не настав» and
 * a day with no work on it arrived at the screen as the same `null` — and the
 * cabinet drew an empty «Огляд» over both, with nothing on it to say which had
 * happened or what to do next.
 */
export function useStats(workerNumber: string, date: string) {
    const {
        data: stats = null,
        error,
        refetch,
    } = useQuery<WorkerStats>({
        queryKey: statsKeys.worker(workerNumber, date),
        queryFn: () => statsApi.getWorkerStats(workerNumber, date),
        enabled: Boolean(workerNumber),
    });

    return { stats, error, fetchStats: refetch };
}
