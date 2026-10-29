import type { QueryClient } from '@tanstack/react-query';

import { directorKeys, foremanKeys, orderKeys, productionKeys } from '@/api/queryKeys';

/**
 * Every list a battery's colour is painted from («Ж-8»).
 *
 * A group recoloured here changes the catalogue, the foreman book's picker,
 * the assembly station's list, the current battery and the orders' article
 * picker at once — the server computes `color` on each — so all of them are
 * stale the moment a colour write succeeds.
 */
export function refreshBatteryColors(queryClient: QueryClient): void {
    for (const queryKey of [
        directorKeys.batteryColors(),
        directorKeys.batteries(),
        foremanKeys.activeBatteries(),
        productionKeys.batteries(),
        productionKeys.settings(),
        orderKeys.articles(),
    ]) {
        void queryClient.invalidateQueries({ queryKey });
    }
}
