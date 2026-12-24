import type { StaffMember } from '@/api/admin.api';
import type { PhotoOnlyPerson, Specialization } from '@/api/staff.api';

/** A row «лише фото» with its place among the staff. */
export interface PhotoOnlyRow extends PhotoOnlyPerson {
    spec_order: number;
}

/**
 * Where the rows «лише фото» stand among the staff («Ж-16b», D4).
 *
 * The one order of people is «посада → прізвище → id», and the server sends
 * these people in it already, with four fields and no rank: a rank would be a
 * fifth thing said about somebody the reader may not open. So the place is
 * worked out from what the reader's own list says. A post somebody on the list
 * holds has that person's rank. A floor post nobody on it holds goes after the
 * last held post before it in «Довідник посад». An office post, pinned to the
 * head by the server and not by the dictionary, goes where the server's own
 * order leaves it: right after the row before.
 */
export function placePhotoOnly(
    people: readonly PhotoOnlyPerson[],
    staff: readonly StaffMember[],
    posts: readonly Specialization[],
    labelOf: (code: string | null | undefined) => string,
): PhotoOnlyRow[] {
    const held = new Map<string, number>();
    for (const w of staff) {
        if (w.spec_order != null) held.set(labelOf(w.specialization), w.spec_order);
    }
    let last = -1;
    return people.map((person) => {
        const label = person.post_label ?? labelOf('');
        let rank = held.get(label);
        if (rank === undefined) {
            const at = posts.findIndex((post) => post.label === label);
            const before =
                at < 0 || posts[at]?.office
                    ? []
                    : posts.slice(0, at).map((post) => held.get(post.label) ?? -1);
            rank = Math.max(last, ...before) + 0.001;
        }
        last = Math.max(last, rank);
        return { ...person, spec_order: rank };
    });
}
