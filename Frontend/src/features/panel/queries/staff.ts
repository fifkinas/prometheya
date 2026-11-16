import { queryOptions } from '@tanstack/react-query';

import { staffKeys } from '@/api/queryKeys';
import { staffApi } from '@/api/staff.api';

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

/** «Система › Принтери»: the printers, their rolls and the label kinds. */
export const printersQuery = () =>
    queryOptions({ queryKey: staffKeys.printers(), queryFn: staffApi.getPrinters });

/** «Люди › Посади»: the posts' dictionary. */
export const postDictionaryQuery = () =>
    queryOptions({ queryKey: staffKeys.postDictionary(), queryFn: staffApi.getPostDictionary });
