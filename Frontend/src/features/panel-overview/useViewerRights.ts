import { useQuery } from '@tanstack/react-query';

import { foremanApi } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';

/**
 * The viewer's rights, read from the session check the panel has already
 * asked (the key `useManagementSession` and `useUiSettings` use), so no card
 * fires a request of its own. Only reads: a card deep in a section must not be
 * able to redirect the browser the way the session gate does.
 *
 * No answer yet, or an error, reads as no rights at all — a card that needs
 * one is then absent rather than drawn and refused.
 */
export function useViewerRights(): {
    permissions: readonly string[];
    has: (right: string) => boolean;
} {
    const { data } = useQuery({
        queryKey: foremanKeys.session(),
        queryFn: () => foremanApi.checkSession(),
        retry: false,
        staleTime: 0,
        gcTime: 0,
    });
    const permissions = data?.status === 'success' ? (data.permissions ?? []) : [];
    return { permissions, has: (right: string) => permissions.includes(right) };
}
