import { queryOptions } from '@tanstack/react-query';

import { orderDraftsApi } from '@/api/orderDrafts.api';
import { orderDraftKeys, orderKeys } from '@/api/queryKeys';

/** «Чернетки» («ЗВ-8»): the caller's own, the newest change first. */
export const draftsQuery = () =>
    queryOptions({ queryKey: orderKeys.drafts(), queryFn: () => orderDraftsApi.list() });

/**
 * One stored draft, for the form to open on. Never served from the cache: the
 * form itself has written it again since, and the fields it opens with must be
 * the ones the server holds now.
 */
export const storedDraftQuery = (token: string) =>
    queryOptions({
        queryKey: orderDraftKeys.one(token),
        queryFn: () => orderDraftsApi.get(token),
        staleTime: Infinity,
        gcTime: 0,
    });
