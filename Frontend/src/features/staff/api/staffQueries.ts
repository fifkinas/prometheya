import { useQuery } from '@tanstack/react-query';

import { adminApi, type StaffMember } from '@/api/admin.api';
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

export const useStaffQuery = (enabled = true) =>
    useQuery<StaffMember[]>({
        queryKey: staffKeys.roster(),
        queryFn: () => adminApi.getStaff(),
        enabled,
        staleTime: 1000 * 60 * 5,
    });
