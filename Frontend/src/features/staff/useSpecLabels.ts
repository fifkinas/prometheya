import { useCallback } from 'react';
import { useQuery } from '@tanstack/react-query';

import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';
import { foremanKeys, staffKeys } from '@/api/queryKeys';
import { getRoleLabel } from '@/lib/roles';

/**
 * The right `GET /admin/specializations` is behind. A viewer without it is
 * answered 403, so the query must not even be attempted for them.
 */
const DICTIONARY_PERMISSION = 'register_workers';

/**
 * Name a post the way the person reading the screen names it.
 *
 * Since «Е5» a dictionary code is an English slug and the Ukrainian lives in
 * `specializations.label_uk`. `getRoleLabel` is a map compiled into the bundle,
 * so it knows the seeded posts and nothing else: a post the director typed in
 * the panel arrives as `motalnyk` and would be printed as `motalnyk`, under
 * somebody's name, on every roster. The dictionary is the only thing that knows
 * that word, so the dictionary answers first.
 *
 * The static map is not retired by this and must not be. «Ж-1b» took away one of
 * its three jobs — «Директор» and «Керівник зміни» are dictionary rows now, so
 * they no longer depend on it — and left the other two: the legacy free-text
 * spellings `normalizeRoleKey` repairs, and every post on a screen whose viewer
 * may not read the dictionary at all, which is most of the shop floor. So the
 * order is dictionary → static map → the raw code, which `getRoleLabel` already
 * returns as its own last resort.
 *
 * **The request is gated, never fired blind.** `enabled` is for a caller that
 * already knows — a palette that has not been opened, a viewer whose rights are
 * in hand — and it is ANDed with the permission rather than replacing it. With
 * nothing passed, the session answer decides: read through the same query key
 * `useManagementSession` uses, so the answer comes out of the cache the panel
 * filled on its way in and no screen asks a second time. Read-only, like
 * `useUiSettings` beside it — a label deep in a list must not be able to
 * navigate the browser away.
 *
 * A viewer the dictionary is shut to loses nothing they had: they read the
 * static map, exactly as before. Disabled means «make no request», not «ignore
 * the answer» — a screen where something else has already filled
 * `staffKeys.specializations()` (the dossier's Select, the registration form)
 * reads it out of that cache and names the post correctly for free.
 */
export function useSpecLabels(options: { enabled?: boolean } = {}) {
    const { data: session } = useQuery({
        queryKey: foremanKeys.session(),
        queryFn: () => foremanApi.checkSession(),
        retry: false,
        staleTime: 0,
        gcTime: 0,
    });

    const permitted = (session?.permissions ?? []).includes(DICTIONARY_PERMISSION);

    const { data: directory } = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: staffApi.getSpecializations,
        enabled: (options.enabled ?? true) && permitted,
        // The same hour every other reader of this key uses: the dictionary
        // changes when a director adds a post, which is not something that
        // happens while a roster is open.
        staleTime: 1000 * 60 * 60,
    });

    return useCallback(
        (code: string | null | undefined): string => {
            if (!code) return getRoleLabel(code);
            // Matched on the stored code exactly, not through
            // `normalizeRoleKey`: the dictionary IS the set of live codes, and
            // folding case here would let «Стажер паяльщик» — a value that is
            // its own label — collide with a slug that transliterates to it.
            const row = directory?.posts.find((spec) => spec.value === code);
            return row?.label || getRoleLabel(code);
        },
        [directory],
    );
}
