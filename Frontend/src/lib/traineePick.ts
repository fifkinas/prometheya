/**
 * The end of an internship, picked group first and post second («Р-20»,
 * owner 20.09.2026).
 *
 * The group is required; the post inside it is not. Left empty, the trial ends
 * on the group's «типова посада» — `default_code`, which the server names only
 * when that post is itself on this trial's offer. Management is never among
 * the groups (the server keeps it off the offer). Posts nobody has filed under
 * a group yet arrive as a group with `code: null` and no default, so a post has
 * to be picked inside it.
 *
 * One module for both doors — the foreman's tablet and «Люди» in the panel —
 * so the two cannot disagree about what an empty post means.
 */

export interface PickChoice {
    code: string;
    label: string;
    group_code?: string | null | undefined;
    is_group_default?: boolean | undefined;
}

export interface PickGroup {
    code: string | null;
    label: string;
    default_code: string | null;
}

/** What goes on the wire: a post, a group, or both — never neither. */
export interface TraineeAnswer {
    chosenSpec?: string;
    chosenGroup?: string;
}

/**
 * The groups to ask for first.
 *
 * A server from before «Р-20» ships no groups at all; the whole offer is then
 * one bucket with no name, and the screen asks for a post the way it used to.
 */
export function groupsOf(promotion: {
    choices: PickChoice[];
    groups?: PickGroup[] | undefined;
}): PickGroup[] {
    if (promotion.groups && promotion.groups.length > 0) return promotion.groups;
    if (promotion.choices.length === 0) return [];
    return [{ code: null, label: '', default_code: null }];
}

/**
 * A group as the value of a control. The unnamed bucket is '-': a group code
 * is lower-case letters only, and '' is what a placeholder option carries.
 */
export function groupKey(group: PickGroup): string {
    return group.code ?? '-';
}

/** The group the pick stands in: the one pressed, or the only one there is. */
export function currentGroup(groups: PickGroup[], picked: string | null): PickGroup | null {
    if (groups.length === 1) return groups[0] ?? null;
    return groups.find((g) => groupKey(g) === picked) ?? null;
}

/** The posts inside a group, in the order the server offered them. */
export function postsIn(choices: PickChoice[], group: PickGroup): PickChoice[] {
    return choices.filter((c) => (c.group_code ?? null) === group.code);
}

/** The answer the two picks make, or null while one is still missing. */
export function answerFor(group: PickGroup | null, post: string | null): TraineeAnswer | null {
    if (!group) return null;
    if (group.code === null) return post ? { chosenSpec: post } : null;
    if (post) return { chosenSpec: post, chosenGroup: group.code };
    return group.default_code ? { chosenGroup: group.code } : null;
}

/** The name of the post an answer ends the trial on. */
export function answerLabel(
    choices: PickChoice[],
    answer: TraineeAnswer,
    group: PickGroup | null,
): string {
    const code = answer.chosenSpec ?? group?.default_code ?? '';
    return choices.find((c) => c.code === code)?.label ?? code;
}
