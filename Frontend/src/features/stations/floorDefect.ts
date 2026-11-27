import type { ScanEvent } from '@/api/production.api';
import type { StationFeedback } from './LastScanFeedback';

/** The three work tables «Брак» is pressed at; the testing bench has its own. */
export type FloorDefectKind = 'assembly' | 'welding' | 'soldering';

/**
 * The stages a pack can have been spoiled at, seen from each table
 * («КЯ-1»): the table's own and the ones before it — the server's
 * `_FLOOR_DEFECT_STAGES`, and it refuses anything else with a sentence.
 */
export const FLOOR_DEFECT_STAGES: Record<FloorDefectKind, readonly string[]> = {
    assembly: ['Збірка'],
    welding: ['Збірка', 'Зварювання'],
    soldering: ['Збірка', 'Зварювання', 'Паяння'],
};

/**
 * The reasons that name a stage of their own («КЯ-10»): «Погана пайка» is the
 * soldering's, and soldering comes after assembly and welding, so a table
 * before it is never offered the reason. A reason not listed here is offered
 * everywhere. The reasons are the director's data; this names only the one
 * seeded reason whose stage its own words give away.
 */
const REASON_STAGE: Record<string, string> = {
    'Погана пайка': 'Паяння',
};

/** The reasons this table may offer: the ones whose stage the pack can have reached here. */
export function reasonsAt<T extends { code: string }>(
    kind: FloorDefectKind,
    reasons: readonly T[],
): T[] {
    return reasons.filter((reason) => {
        const stage = REASON_STAGE[reason.code];
        return stage === undefined || FLOOR_DEFECT_STAGES[kind].includes(stage);
    });
}

/** The stage chosen when the dialog opens: the one before this table. */
export const FLOOR_DEFECT_DEFAULT: Record<FloorDefectKind, string> = {
    assembly: 'Збірка',
    welding: 'Збірка',
    soldering: 'Зварювання',
};

/**
 * The serial «Брак» opens with: the last pack this screen heard about — an
 * answer in this session, a refused one or one kept on the device («СК-20»)
 * included, else the table's last
 * recorded event after a reload.
 */
export function lastSerialOf(
    feedback: StationFeedback | null,
    lastScan: ScanEvent | null,
): string | null {
    if (feedback?.kind === 'refusal' || feedback?.kind === 'queued') return feedback.serial;
    // «Р-27p»: the printer's test label is no pack; «Брак» keeps the last real one.
    if (feedback?.kind === 'diagnostic') return lastScan?.serial ?? null;
    if (feedback) return feedback.result.unit.serial;
    return lastScan?.serial ?? null;
}
