import { useQuery } from '@tanstack/react-query';

import { adminApi, selectForemen, type StaffMember } from '@/api/admin.api';
import { staffKeys } from '@/api/queryKeys';

/**
 * The staff roster, fetched once and shared.
 *
 * `/admin/leaderboard` returns every worker with their codes and pay rates, so
 * it is not a cheap call. Four screens each used to request it separately, and
 * the warehouse screen and the director's warehouse tab additionally kept
 * byte-identical copies of the "keep only foremen" filter under the same
 * `foremen_list` query key — two definitions racing to fill one cache entry.
 */

export const useStaffQuery = (enabled: boolean = true) =>
    useQuery<StaffMember[]>({
        queryKey: staffKeys.roster(),
        queryFn: () => adminApi.getStaff(),
        enabled,
        staleTime: 1000 * 60 * 5,
    });

/**
 * Foremen only — who material may be issued to.
 *
 * Deliberately derived from the same cache entry rather than a query of its
 * own: `select` runs on the shared roster, so opening the warehouse next to
 * the director's panel costs one request, not two.
 */
export const useForemenQuery = (enabled: boolean = true) =>
    useQuery<StaffMember[], Error, StaffMember[]>({
        queryKey: staffKeys.roster(),
        queryFn: () => adminApi.getStaff(),
        select: selectForemen,
        enabled,
        staleTime: 1000 * 60 * 5,
    });
