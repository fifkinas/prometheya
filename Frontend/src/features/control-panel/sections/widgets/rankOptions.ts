import type { SelectOption } from '@/components/ui';
import type { SystemRole } from '@/api/staff.api';
import { FULL_AUTHORITY_RANK, canAssignRank } from '@/lib/roles';

/**
 * «Рівень 3 — як «Бригадир»»: the number alone means nothing to a director.
 * Derived from the bundles that actually sit on that step rather than from a
 * table of names — a hardcoded one would be wrong the day a bundle moves.
 *
 * Its own module rather than a helper inside RoleBundleModal, because two
 * dialogs offer the same ladder — a named bundle and, since D1, a post's
 * rights — and a component file may export nothing but its component.
 */
export function rankOptions(
    roles: SystemRole[],
    viewerRank: number,
    currentRank: number,
    floor: number,
): SelectOption[] {
    const namesByRank = new Map<number, string[]>();
    for (const role of roles) {
        namesByRank.set(role.rank, [...(namesByRank.get(role.rank) ?? []), role.label]);
    }
    // Full authority reaches its own step; everyone below stops one short of
    // theirs. That is the difference that used to grey out «Директор».
    const ceiling = viewerRank >= FULL_AUTHORITY_RANK ? viewerRank : viewerRank - 1;
    const highest = Math.max(ceiling, currentRank, 0);
    const options: SelectOption[] = [];
    for (let rank = 0; rank <= highest; rank += 1) {
        const peers = namesByRank.get(rank) ?? [];
        options.push({
            value: String(rank),
            label: peers.length ? `Рівень ${rank} - як «${peers.join('», «')}»` : `Рівень ${rank}`,
            // Out of the viewer's reach, or below the floor a protected bundle
            // may not sink under.
            disabled: !canAssignRank(viewerRank, rank) || rank < floor,
        });
    }
    return options;
}
