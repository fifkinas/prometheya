import { useQuery } from '@tanstack/react-query';

import { staffApi } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';

/**
 * How many trial questions are open, for the badge on «Люди» («Р-17», owner
 * 20.09.2026: the question reaches «Груп лідер» and «Керівник зміни» in the
 * control panel too, not only on the tablet).
 *
 * The same rows and key as the section's own list («Стажування закінчилось»),
 * so the badge and the list are one request and can never disagree. The night
 * that opens a question pushes a dashboard signal; the minute poll is the
 * safety net for a socket that died quietly. `enabled` false answers 0 and asks
 * the server nothing — somebody the question is not put to has no badge.
 */
export function useOpenTrialCount(enabled: boolean): number {
    const { data } = useQuery({
        queryKey: staffKeys.traineePromotions(),
        queryFn: staffApi.getTraineePromotions,
        enabled,
        refetchInterval: 60_000,
    });
    useDashboardChannel(staffKeys.traineePromotions(), enabled);
    return enabled ? (data?.length ?? 0) : 0;
}
