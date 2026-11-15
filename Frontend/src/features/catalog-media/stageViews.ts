/**
 * The stage views of a battery model, worked out without React or three.js
 * («Р-25g-c»).
 *
 * Every station kind sees the model its own way: each layer `shown`, a
 * `ghost` (pale, never answers a touch) or `hidden`. The defaults live on the
 * server (`Backend/core/stage_views.py`), a card may override layers from the
 * tuning screen, and the file carries the effective views of all four stages
 * in its root extras. This module only applies a view to parts, counts the
 * result and compares two views — it decides no view itself.
 */

import type { LayerState, StageView, StageViewsBlock } from '@/api/catalog.api';
import type { StationKind } from '@/api/production.api';
import { STATION_KIND_LABELS } from '@/features/production/stageLabels';

import type { PartRef, PartState } from './partStates';

/**
 * The stages whose view a person may change — «ВТК» always sees the whole
 * product, and so does packing («ЗВ-3»): a packed pack is the finished one,
 * and `ck_catalog_stage_views_stage` names no packing view.
 */
export type EditableStage = Exclude<StationKind, 'testing' | 'packing'>;

export const EDITABLE_STAGES: readonly EditableStage[] = ['assembly', 'welding', 'soldering'];

export const isEditableStage = (stage: string): stage is EditableStage =>
    (EDITABLE_STAGES as readonly string[]).includes(stage);

/** The station's button back from «Увесь виріб» to its own view. */
export const VIEW_BUTTON: Record<EditableStage, string> = {
    assembly: 'Вигляд збірки',
    welding: 'Вигляд зварювання',
    soldering: 'Вигляд пайки',
};

/** The stage's name, the one the station's header uses: «Паяння». */
export const stageLabel = (stage: StationKind): string => STATION_KIND_LABELS[stage];

/** The layer of the solder points — the one «Показати лише точки пайки» keeps. */
export const SOLDER_LAYER = 'solder';

/** «Показати лише точки пайки»: the solder shown, every other layer a ghost. Never saved. */
export function solderOnlyView(codes: readonly string[]): StageView {
    const view: StageView = {};
    for (const code of codes) view[code] = code === SOLDER_LAYER ? 'shown' : 'ghost';
    return view;
}

/**
 * The `own` map `resolvePartStates` takes, under a view: each part wears its
 * layer's state, and its own eye still hides it. A layer the view does not
 * name is shown.
 */
export function ownFromView(
    parts: readonly PartRef[],
    view: StageView,
    own: ReadonlyMap<number, PartState> = new Map(),
): Map<number, PartState> {
    const states = new Map<number, PartState>();
    for (const { pid, layer } of parts) {
        states.set(pid, own.get(pid) === 'hidden' ? 'hidden' : (view[layer] ?? 'shown'));
    }
    return states;
}

export interface StateCounts {
    shown: number;
    ghost: number;
    hidden: number;
}

/** How many parts are in each state — always parts, never layers. */
export function stateCounts(states: ReadonlyMap<number, PartState>): StateCounts {
    const counts: StateCounts = { shown: 0, ghost: 0, hidden: 0 };
    for (const state of states.values()) counts[state] += 1;
    return counts;
}

/** «Показано 59 · фоном 180 · сховано 18». */
export const countsLine = ({ shown, ghost, hidden }: StateCounts): string =>
    `Показано ${shown} · фоном ${ghost} · сховано ${hidden}`;

/** True when two views give some layer a different state. */
export function viewsDiffer(a: StageView, b: StageView): boolean {
    const codes = new Set([...Object.keys(a), ...Object.keys(b)]);
    for (const code of codes) if ((a[code] ?? 'shown') !== (b[code] ?? 'shown')) return true;
    return false;
}

/** True when the card has saved differences from the default for this stage. */
export const hasSavedDifferences = (block: StageViewsBlock, stage: string): boolean =>
    Object.keys(block.saved[stage] ?? {}).length > 0;

/**
 * The stages whose effective view is not what the file on the tables carries.
 * A file without views shows the whole product at every station, so that is
 * what an effective view is compared with there.
 */
export function waitingStages(block: StageViewsBlock): { code: string; label: string }[] {
    return block.stages
        .filter((stage) => {
            const effective = block.effective[stage.code] ?? {};
            const onFile = block.on_file?.[stage.code] ?? {};
            return viewsDiffer(effective, onFile);
        })
        .map((stage) => ({ code: stage.code, label: stage.label_uk }));
}

/** The header's words for the views that wait for a publish, one stage or several. */
export function waitingWords(labels: readonly string[]): string | null {
    if (labels.length === 0) return null;
    const names = labels.map((label) => `«${label}»`).join(', ');
    return `${labels.length === 1 ? 'вигляд' : 'вигляди'} ${names} ще не на столах`;
}

/**
 * The legend under a station's model: the labels of the layers the view
 * shows, in the view's own order (what the stage works on first), and only
 * the layers this model has.
 */
export function shownLabels(view: StageView, labelOf: ReadonlyMap<string, string>): string[] {
    return Object.entries(view)
        .filter(([code, state]) => state === 'shown' && labelOf.has(code))
        .map(([code]) => labelOf.get(code) ?? code);
}

/** The three words of the three-way control, in the order it draws them. */
export const STATE_WORDS: Record<LayerState, string> = {
    shown: 'Показано',
    ghost: 'Фоном',
    hidden: 'Сховано',
};
