import { useQuery } from '@tanstack/react-query';

import { staffKeys } from '@/api/queryKeys';
import { staffApi } from '@/api/staff.api';
import { useIdleValue } from '@/hooks/useIdleValue';

/** How long the name has to stand still before the form asks (P-159 D3). */
export const SIMILAR_ASK_DELAY_MS = 400;

/** Two words at least: one word matches half the plant, and the server says nothing for it. */
function twoWords(name: string): boolean {
    return name.trim().split(/\s+/).filter(Boolean).length >= 2;
}

/**
 * «ДЛ-1a»: who is already in the system under the name being typed.
 *
 * Asked 400 ms after the name has two words, not on every keystroke, and
 * keyed by the settled name, so an answer for «Петренко І» can never be drawn
 * under «Петренко Іван». `enabled` lets the card's rename ask only once the
 * name has actually moved off the stored one.
 */
export function useSimilarPeople(
    name: string,
    { excludeId = null, enabled = true }: { excludeId?: number | null; enabled?: boolean } = {},
) {
    const settled = useIdleValue(name.trim(), SIMILAR_ASK_DELAY_MS);
    // Read while the field still says it: a name cleared or shortened must not
    // keep the last answer on screen for the length of the pause.
    const current = name.trim() === settled ? settled : '';
    const asks = enabled && twoWords(current);
    const query = useQuery({
        queryKey: staffKeys.similar(current, excludeId),
        queryFn: () => staffApi.findSimilar(current, excludeId),
        enabled: asks,
        staleTime: 30_000,
    });
    return asks ? query.data : undefined;
}
