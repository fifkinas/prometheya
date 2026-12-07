import { queryOptions } from '@tanstack/react-query';

import { directorApi, type ActionLog, type ActionLogPeriod } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';

/**
 * The main read of a panel tab, as ONE definition its screen and the panel's
 * prefetch both use («Р-27i», m2) — one module per API, so a screen imports
 * only the API it reads (and a test that mocks that API mocks all it needs).
 *
 * A prefetch is only worth its request if it fills the very cache entry the
 * screen then reads: the same key AND the same function. Written twice, the
 * two drift apart and the prefetched answer sits unread under a key nobody
 * asks for. So each screen spreads its builder and adds only its own polling.
 */

/** «Каталог › Батареї»: the battery cards. */
export const batteriesQuery = () =>
    queryOptions({ queryKey: directorKeys.batteries(), queryFn: () => directorApi.getBatteries() });

/**
 * «Каталог › Елементи»: the cells, retired ones included, under the one key
 * the directory has — «Елементи» is where a retired cell is brought back.
 */
export const cellsQuery = () =>
    queryOptions({ queryKey: directorKeys.cells(), queryFn: () => directorApi.getCells(true) });

/** «Безпека › Журнал» as it always opens: the newest lines, no period. */
export const actionLogsQuery = () =>
    queryOptions({
        queryKey: directorKeys.actionLogs(),
        queryFn: (): Promise<ActionLog[] | ActionLogPeriod> => directorApi.getActionLogs(),
    });

/**
 * The office card of «Звернення» (`WorkerRequestsPanel`) and the menu's
 * «нове» count of the unread ones (`useUnreadRequestCount`, «ЗК-4») — one
 * read, so the mark and the card can never disagree. The 120 s poll belongs
 * to the definition, not to either caller (invariant 24): the card opens on
 * rights the dashboard socket refuses (it accepts VIEW_ALL_LOGS only), so for
 * a bookkeeper the poll is the only way an ask arrives, and the mark must
 * arrive with it.
 */
export const workerRequestsQuery = () =>
    queryOptions({
        queryKey: directorKeys.workerRequests(),
        queryFn: () => directorApi.getWorkerRequests(),
        refetchInterval: 120_000,
    });
