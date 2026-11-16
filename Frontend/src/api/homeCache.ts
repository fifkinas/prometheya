import type { QueryClient } from '@tanstack/react-query';

import { homeKeys } from '@/api/queryKeys';

/**
 * Forget every home read except the session question («СК-45»).
 *
 * A home cache entry names no person in its key: `['home', 'pay', month]` is
 * whoever the cookie belongs to right now. When that person may change — the
 * cabinet is left (a 401, «Вийти», another session in the same tab) or a new
 * login is confirmed — the next cabinet must draw from the server, never show
 * the last person's pay or profile while its own request is still on the way.
 * The session entry stays: it holds the sentence about a session that ended,
 * and the login door is driven by it.
 */
export function dropHomeReads(queryClient: QueryClient): void {
    queryClient.removeQueries({
        predicate: (query) =>
            query.queryKey[0] === homeKeys.all[0] && query.queryKey[1] !== homeKeys.session()[1],
    });
}
