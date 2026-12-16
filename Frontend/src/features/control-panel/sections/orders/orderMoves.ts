import type { QueryClient } from '@tanstack/react-query';

import { orderKeys, productionKeys } from '@/api/queryKeys';

/**
 * After a write that moves what left the plant: a truck, a void, a truck's
 * correction, a close by hand or a continued order (P-221). The orders read
 * again, and so does «Зараз на ділянках» with the rack lists behind its
 * cells: the floor leaves out the packs presumed gone on trucks, and the
 * `production` topic of the scans does not fire for a write at a desk.
 */
export function refreshAfterOrderMove(queryClient: QueryClient): void {
    void queryClient.invalidateQueries({ queryKey: orderKeys.all });
    void queryClient.invalidateQueries({ queryKey: productionKeys.dashboardAll() });
    void queryClient.invalidateQueries({ queryKey: productionKeys.rackAll() });
}
