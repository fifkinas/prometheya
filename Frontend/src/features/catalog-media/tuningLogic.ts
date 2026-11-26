/**
 * The tree of «Налаштування моделі», worked out without React or three.js
 * («Р-25g-b»).
 *
 * The server sends `groups` — the parts AS THEY WILL BE once the drafts are
 * live, in display order — and this module only arranges them: layer → group
 * → part, the search over both names, the marks filter and every count, which
 * is always in parts, never in groups. Nothing here decides a layer or a
 * name; that is the server's, and the browser paints what it said.
 */

import { plural } from '@/lib/plural';
import type {
    PendingState,
    TuningGroup,
    TuningMark,
    TuningRuleBody,
    TuningSubject,
} from '@/api/catalog.api';

export type TreeFilter = 'all' | 'marked';

export interface TreeLayer {
    code: string;
    label: string;
    /** Parts in the groups shown under this layer. */
    parts: number;
    /** Holds a red mark (no name, not recognised) — such a layer starts open. */
    danger: boolean;
    groups: TuningGroup[];
}

export interface Tree {
    layers: TreeLayer[];
    /** Parts of every group, whatever the search says — the M of the header. */
    totalParts: number;
    /** Parts of the groups carrying any mark — the N of «Лише з позначками · N». */
    markedParts: number;
    /** Parts without a name, and the groups they are in. */
    unnamedParts: number;
    unnamedGroups: number;
    /** Parts the server could not place by name. */
    unrecognisedParts: number;
    /** Layers that hold at least one part. */
    layerCount: number;
}

const DANGER: ReadonlySet<TuningMark> = new Set<TuningMark>(['unnamed', 'unrecognised']);

export const isDanger = (mark: TuningMark): boolean => DANGER.has(mark);

/** Search over the name on the tables and the CAD name, a part's own name included. */
export function matchesQuery(group: TuningGroup, query: string): boolean {
    const needle = query.trim().toLocaleLowerCase('uk');
    if (!needle) return true;
    const haystack = [group.name_uk, group.cad_name, ...group.members.map((m) => m.name_uk)];
    return haystack.some((text) => text.toLocaleLowerCase('uk').includes(needle));
}

/**
 * Arrange the groups under their layers.
 *
 * Layers come in the order their first group comes (the server's display
 * order), named by the nine labels of `layers` when they are there. A layer
 * with nothing left after the search or the filter is dropped from the list
 * — an empty heading would read as «this layer has no parts».
 */
export function buildTree(
    groups: readonly TuningGroup[],
    labels: readonly { code: string; label_uk: string }[],
    query: string,
    filter: TreeFilter,
): Tree {
    const labelOf = new Map(labels.map((layer) => [layer.code, layer.label_uk]));
    const byCode = new Map<string, TreeLayer>();
    const order: string[] = [];
    let totalParts = 0;
    let markedParts = 0;
    let unnamedParts = 0;
    let unnamedGroups = 0;
    let unrecognisedParts = 0;
    const present = new Set<string>();

    for (const group of groups) {
        totalParts += group.count;
        present.add(group.layer);
        if (group.mark !== null) markedParts += group.count;
        if (group.mark === 'unnamed') {
            unnamedParts += group.count;
            unnamedGroups += 1;
        }
        if (group.mark === 'unrecognised') unrecognisedParts += group.count;

        let layer = byCode.get(group.layer);
        if (!layer) {
            layer = {
                code: group.layer,
                label: labelOf.get(group.layer) ?? group.layer_label,
                parts: 0,
                danger: false,
                groups: [],
            };
            byCode.set(group.layer, layer);
            order.push(group.layer);
        }
        if (isDanger(group.mark)) layer.danger = true;
        if (filter === 'marked' && group.mark === null) continue;
        if (!matchesQuery(group, query)) continue;
        layer.groups.push(group);
        layer.parts += group.count;
    }

    return {
        layers: order
            .map((code) => byCode.get(code))
            .filter((layer): layer is TreeLayer => layer !== undefined && layer.groups.length > 0),
        totalParts,
        markedParts,
        unnamedParts,
        unnamedGroups,
        unrecognisedParts,
        layerCount: present.size,
    };
}

/** One row of an opened «×N»: a part, with its own values when the server listed it. */
export interface PartRow {
    pid: number;
    name_uk: string;
    layer: string;
    layer_label: string;
    draft: boolean;
    /** True when this part's values differ from its group's row. */
    own: boolean;
}

/**
 * Why one part is in its layer, as the one-part editor says it («Р-25h»):
 * «за назвою», «за деталлю вище: …», «за матеріалом: …», «ваше правило».
 * Null when nothing placed it («Інше» says so itself) or the server sent no
 * reason for this part.
 */
export function reasonWords(group: TuningGroup, pid: number): string | null {
    const reason = group.reasons.find((entry) => entry.pid === pid);
    if (!reason) return null;
    switch (reason.kind) {
        case 'name':
            return 'за назвою';
        case 'ancestor':
            return reason.name ? `за деталлю вище: ${reason.name}` : null;
        case 'material':
            return reason.name ? `за матеріалом: ${reason.name}` : null;
        case 'rule':
            return 'ваше правило';
        case 'other':
            return null;
    }
}

export function partRows(group: TuningGroup): PartRow[] {
    const members = new Map(group.members.map((member) => [member.pid, member]));
    return [...group.pids]
        .sort((a, b) => a - b)
        .map((pid) => {
            const member = members.get(pid);
            return member
                ? {
                      pid,
                      name_uk: member.name_uk,
                      layer: member.layer,
                      layer_label: member.layer_label,
                      draft: member.draft,
                      own: true,
                  }
                : {
                      pid,
                      name_uk: group.name_uk,
                      layer: group.layer,
                      layer_label: group.layer_label,
                      draft: false,
                      own: false,
                  };
        });
}

/**
 * The layer each part is in once the drafts are live: its group's, unless the
 * server listed the part as a member of its own. What the scene's muted
 * «Інше» and the layer eyes follow.
 */
export function layerByPid(groups: readonly TuningGroup[]): Map<number, string> {
    const layers = new Map<number, string>();
    for (const group of groups) {
        for (const pid of group.pids) layers.set(pid, group.layer);
        for (const member of group.members) layers.set(member.pid, member.layer);
    }
    return layers;
}

/** The group a part belongs to — what a click in the scene selects. */
export function groupOfPid(groups: readonly TuningGroup[], pid: number): TuningGroup | null {
    return groups.find((group) => group.pids.includes(pid)) ?? null;
}

/** «1 зміна», «3 зміни», «5 змін». */
export const changesWord = (count: number): string =>
    `${count} ${plural(count, 'зміна', 'зміни', 'змін')}`;

/** «1 деталь», «2 деталі», «5 деталей». */
export const partsWord = (count: number): string =>
    `${count} ${plural(count, 'деталь', 'деталі', 'деталей')}`;

export interface RuleDraft {
    group: TuningGroup;
    /** One opened part's node index, or null for the whole group. */
    pid: number | null;
    name: string;
    layer: string;
    cardOnly: boolean;
    subject: TuningSubject;
    geometrySha: string;
}

/**
 * The one request a save sends, or null when nothing was changed.
 *
 * A whole group is named by what makes it a group — its CAD name, or the look
 * of a nameless body; one opened part by its node index, valid only for this
 * file's geometry. A field goes into the rule when the person changed it, and
 * also when a draft already changed it: the server replaces the draft on the
 * same key, and a second save that carried only the layer would otherwise
 * drop the name the first one gave.
 */
export function ruleFor({
    group,
    pid,
    name,
    layer,
    cardOnly,
    subject,
    geometrySha,
}: RuleDraft): TuningRuleBody | null {
    const member = pid === null ? undefined : group.members.find((entry) => entry.pid === pid);
    const currentName = member?.name_uk ?? group.name_uk;
    const currentLayer = member?.layer ?? group.layer;
    const typed = name.trim();
    const nameChanged = typed !== currentName;
    const layerChanged = layer !== currentLayer;
    if (!nameChanged && !layerChanged) return null;

    const draftedName =
        pid === null
            ? group.was !== null && group.was.name_uk !== group.name_uk
            : member?.draft === true && member.name_uk !== group.name_uk;
    const draftedLayer =
        pid === null
            ? group.was !== null && group.was.layer !== group.layer
            : member?.draft === true && member.layer !== group.layer;

    const body: TuningRuleBody =
        pid === null
            ? { subject, match_kind: group.match_kind, match_key: group.match_key }
            : { subject, match_kind: 'node', match_key: String(pid), media_sha: geometrySha };
    if (nameChanged || draftedName) body.name_uk = typed;
    if (layerChanged || draftedLayer) body.layer_code = layer;
    if (pid === null && group.match_kind === 'name') body.card_only = cardOnly;
    return body;
}

export interface PublishButton {
    label: string;
    enabled: boolean;
}

/**
 * The live subject's one button.
 *
 * With drafts it names how many go to the tables. With none and a stale file
 * — the file on the tables does not carry what is live now (an old file
 * without part stamps, a renamed layer) — it offers to rewrite the file.
 * With neither there is nothing to send, and it says so by being disabled.
 */
export function publishButton(draftCount: number, stale: boolean, waitingViews = 0): PublishButton {
    if (draftCount > 0) {
        return { label: `Показувати на столах: ${changesWord(draftCount)}`, enabled: true };
    }
    // «Р-25g-c»: a saved stage view reaches the tables the way a draft does.
    if (waitingViews > 0) return { label: 'Показувати на столах', enabled: true };
    if (stale) return { label: 'Оновити модель на столах', enabled: true };
    return { label: 'Показувати на столах', enabled: false };
}

/**
 * What the screen is about, read from the card's queue state (brief §5).
 *
 * A job in the queue or being compressed wins: the screen waits for it. A
 * processed one is the thing to tune — even with a confirmed model on the
 * tables, because confirming it is the next step. A failed job is said
 * first; the person may then choose to tune the model the tables already
 * show (`preferLive`). With no job, the confirmed model is tuned; with
 * neither, there is nothing to open.
 */
export type ScreenState =
    | { kind: 'processing'; hasLive: boolean }
    | { kind: 'failed'; hasLive: boolean }
    | { kind: 'none' }
    | { kind: 'tune'; subject: TuningSubject; hasLive: boolean };

export function screenStateOf(queue: PendingState, preferLive: boolean): ScreenState {
    const hasLive = queue.live !== null;
    const status = queue.job?.status;
    if (status === 'queued' || status === 'processing') return { kind: 'processing', hasLive };
    if (status === 'ready') return { kind: 'tune', subject: 'pending', hasLive };
    if (status === 'failed' && !(preferLive && hasLive)) return { kind: 'failed', hasLive };
    if (hasLive) return { kind: 'tune', subject: 'live', hasLive };
    return { kind: 'none' };
}

/** «1 група», «2 групи», «5 груп». */
export const groupsWord = (count: number): string =>
    `${count} ${plural(count, 'група', 'групи', 'груп')}`;

/** The locative after a part count: «у 1 шарі», «у 8 шарах». */
export const inLayersWord = (count: number): string =>
    `у ${count} ${count % 10 === 1 && count % 100 !== 11 ? 'шарі' : 'шарах'}`;
