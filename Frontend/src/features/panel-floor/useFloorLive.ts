import { useQuery } from '@tanstack/react-query';

import { floorApi } from '@/api/floor.api';
import { floorKeys } from '@/api/queryKeys';

/**
 * The partner's three parts read one answer, polled every 30 s («ЗВ-4»,
 * P-127): no socket carries the floor to an outside reader, and half a minute
 * is fresh enough for a plan of who sits where and what was made today. The
 * three parts share the one cache entry, so switching between them does not
 * read the floor again.
 */
export const FLOOR_POLL_MS = 30_000;

export function useFloorLive() {
    return useQuery({
        queryKey: floorKeys.live(),
        queryFn: floorApi.live,
        refetchInterval: FLOOR_POLL_MS,
        retry: false,
    });
}
