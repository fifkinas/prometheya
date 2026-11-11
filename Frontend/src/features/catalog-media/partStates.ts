/**
 * What each part of a model is drawn as, decided without three.js («Р-25g-b»).
 *
 * Three states and nothing else: `shown` — the part as the file paints it;
 * `ghost` — 25 % opacity, no depth write, not pickable; `hidden` — not drawn.
 * The tuning screen keeps the switches in React and asks this function for
 * the answer; the scene only paints it. The stage views of the next row
 * («Збірка», «Паяння», …) are one more source of `ghost` and `hidden` in the
 * `own` map, and reuse this function as it is.
 */

export type PartState = 'shown' | 'ghost' | 'hidden';

/** A part as this function needs it: its node index and the layer it is in NOW (drafts included). */
export interface PartRef {
    pid: number;
    layer: string;
}

export interface PartStateInputs {
    parts: readonly PartRef[];
    /** Layer codes whose eye is off. */
    hiddenLayers: ReadonlySet<string>;
    /** A part's own state, set by its eye or by its group's eye; absent = `shown`. */
    own: ReadonlyMap<number, PartState>;
    /** The selected group's parts, or null when nothing is selected. */
    selection: ReadonlySet<number> | null;
}

/**
 * Each part's state, by one rule:
 *
 * - hidden, when its layer's eye is off or its own state is `hidden`;
 * - ghost, when its own state is `ghost`, or when something is selected and
 *   it is not part of the selection;
 * - shown otherwise.
 *
 * Hidden wins over the selection: a part the person switched off does not
 * come back pale because another group was clicked.
 */
export function resolvePartStates({
    parts,
    hiddenLayers,
    own,
    selection,
}: PartStateInputs): Map<number, PartState> {
    const states = new Map<number, PartState>();
    for (const { pid, layer } of parts) {
        const mine = own.get(pid);
        if (hiddenLayers.has(layer) || mine === 'hidden') states.set(pid, 'hidden');
        else if (mine === 'ghost' || (selection !== null && !selection.has(pid))) {
            states.set(pid, 'ghost');
        } else states.set(pid, 'shown');
    }
    return states;
}

/** The N of «Показано N із M деталей»: a pale part is on screen, a hidden one is not. */
export function shownCount(states: ReadonlyMap<number, PartState>): number {
    let shown = 0;
    for (const state of states.values()) if (state !== 'hidden') shown += 1;
    return shown;
}
