import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { changesApi, type ChangesList } from '@/api/changes.api';
import { changesKeys } from '@/api/queryKeys';
import { useToast } from '@/components/ui';

/**
 * The one read of «Нововведення» («Ю») the whole panel shares.
 *
 * Polled every five minutes, which is also how a tab left open all day learns
 * that the server was deployed under it (the stale line, decision 7): the
 * service worker only looks for a new build when the page is navigated, and
 * the panel is one page that is never navigated.
 */
export const CHANGES_REFETCH_MS = 5 * 60 * 1000;

export function useChanges(enabled = true) {
    return useQuery({
        queryKey: changesKeys.list(),
        queryFn: () => changesApi.list(),
        enabled,
        staleTime: 60 * 1000,
        refetchInterval: CHANGES_REFETCH_MS,
        retry: false,
    });
}

/**
 * «Прочитано»: everything up to the newest entry shown stops being new.
 *
 * The cache takes the server's stamp only once the server has kept it — a
 * refused write leaves every «нове» where it was and says why (invariant 29).
 */
export function useMarkChangesSeen() {
    const queryClient = useQueryClient();
    const toast = useToast();
    return useMutation({
        mutationFn: (upTo: string) => changesApi.markSeen(upTo),
        onSuccess: (stamp) => {
            queryClient.setQueryData<ChangesList>(changesKeys.list(), (old) =>
                old ? { ...old, seen_at: stamp } : old,
            );
        },
        onError: (error: Error) =>
            toast.error(
                error.message || 'Не вдалося позначити нововведення прочитаними. Спробуйте ще раз.',
                6000,
            ),
    });
}
