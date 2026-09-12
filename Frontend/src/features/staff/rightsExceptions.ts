import type { QueryClient } from '@tanstack/react-query';

import { adminApi, type RightsReset, type WorkerRights } from '@/api/admin.api';
import { staffKeys } from '@/api/queryKeys';

/**
 * One personal deviation from the post's base, named for a person to read.
 *
 * «К-N6» (owner, 11.09.2026): a post change used to wipe these after one
 * `confirm()` that said «особисті винятки зникнуть» without saying which. The
 * dialog now names each of them, and this is the shape it names them in.
 */
export interface RightsException {
    code: string;
    label: string;
    /** `granted` — handed out beyond the base; `revoked` — taken away from it. */
    kind: 'granted' | 'revoked';
}

/**
 * The badge «Права» draws beside the same row, so the dialog and the matrix
 * use one word for one fact.
 */
export const EXCEPTION_BADGE: Record<RightsException['kind'], string> = {
    granted: 'змінено вручну',
    revoked: 'знято вручну',
};

/**
 * The person's exceptions in the order the matrix lists rights.
 *
 * Labels come from `all_permissions` — the server's own PERMISSION_LABELS — so
 * a right is called here what «Права» calls it.
 *
 * `granted`/`revoked` carry the codes this release still has a right for; a
 * retired one the row never lost arrives in `unknown_overrides` and is listed
 * under the code it is stored as, at the end. It has no name to be called by,
 * and dropping it would make this list shorter than the count the server
 * wipes and the journal reports — which is the one thing it may not be.
 */
export function rightsExceptions(rights: WorkerRights): RightsException[] {
    const labels = new Map(rights.all_permissions.map((p) => [p.code, p.label]));
    const position = new Map(rights.all_permissions.map((p, i) => [p.code, i]));
    const retired = rights.unknown_overrides ?? { granted: [], revoked: [] };
    const rows: RightsException[] = [
        ...[...rights.granted, ...retired.granted].map((code) => ({
            code,
            label: labels.get(code) ?? code,
            kind: 'granted' as const,
        })),
        ...[...rights.revoked, ...retired.revoked].map((code) => ({
            code,
            label: labels.get(code) ?? code,
            kind: 'revoked' as const,
        })),
    ];
    const at = (code: string) => position.get(code) ?? Number.MAX_SAFE_INTEGER;
    return rows.sort((a, b) => at(a.code) - at(b.code));
}

/**
 * The exceptions a post change would wipe, read fresh when the question is asked.
 *
 * `null` means «not known to this viewer» — the rights payload is behind
 * `assign_roles`, or the read failed — and the dialog then offers both answers
 * without a list rather than refusing to change the post at all. Fetched, not
 * read from the cache: the matrix is edited from two panels, and a list five
 * minutes old would name rights that are no longer there.
 */
export async function fetchRightsExceptions(
    queryClient: QueryClient,
    workerId: number,
): Promise<RightsException[] | null> {
    try {
        const rights = await queryClient.fetchQuery({
            queryKey: staffKeys.workerRights(workerId),
            queryFn: () => adminApi.getWorkerRights(workerId),
            staleTime: 0,
        });
        return rightsExceptions(rights);
    } catch {
        return null;
    }
}

/**
 * What the server did to the person's rights, in the words of its own journal.
 *
 * The kept answer is the owner's sentence word for word; the wipe is the tail
 * of the journal line («…застосовано права посади, знято винятків: {n}»), with
 * the post's name where the journal has the two posts.
 */
export function rightsResetLine(reset: RightsReset): string {
    if ((reset.kept_overrides ?? 0) > 0) {
        return `Посада змінена: персональні винятки збережено (${reset.kept_overrides})`;
    }
    return (
        `Застосовано права посади: ${reset.new_role_label}` +
        (reset.removed_overrides > 0 ? `, знято винятків: ${reset.removed_overrides}` : '')
    );
}
