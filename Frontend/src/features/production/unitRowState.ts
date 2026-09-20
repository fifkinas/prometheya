import type { UnitState } from '@/api/production.api';
import { UNIT_STAGE_LABELS, unitStageLabel } from './stageLabels';

/**
 * What became of one printed serial, in one word («П-1», 20.09.2026).
 *
 * The station's «щойно надруковано» rows and the phone's «Стіл» tab ask the
 * same question about the same run, so the reading lives here and neither
 * screen spells a sentence of its own.
 *
 * The answer comes from the server (GET /production/units) rather than from
 * what the page remembers pressing: a Chromium restart empties the tab, the
 * phone beside it never had it, and the row has to tell paper from packs
 * hours later. A serial the answer leaves out is a label somebody erased, and
 * the row says so instead of showing a blank.
 */

const KYIV_HM = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    hour: '2-digit',
    minute: '2-digit',
});

function timeOf(value: string): string | null {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : KYIV_HM.format(date);
}

export interface UnitRow {
    /** The word for this serial, or null while the server's answer is on its way. */
    text: string | null;
    /**
     * Whether «Передрукувати» belongs on the row. A label in the bin and a
     * label erased are both refused by the server, and a button that can only
     * refuse is worse than no button.
     */
    reprintable: boolean;
    tone: 'idle' | 'done' | 'gone';
}

/** One place for the colour too, so the wall and the phone agree on both. */
export const UNIT_ROW_TONE: Record<UnitRow['tone'], string> = {
    idle: 'text-ink-muted',
    done: 'text-success',
    gone: 'text-warning',
};

/**
 * The row for one serial, paired BY SERIAL and never by position: a serial
 * the server no longer holds is left out of the answer rather than refusing
 * the whole list, so the two lists are different lengths on purpose.
 */
export function unitRow(serial: string, states: readonly UnitState[] | undefined): UnitRow {
    // Nothing has come back yet. Drawing «не відскановано» here would put that
    // word over a pack that was scanned an hour ago, for as long as the
    // request takes.
    if (states === undefined) return { text: null, reprintable: true, tone: 'idle' };

    const state = states.find((row) => row.serial === serial);
    if (state === undefined) return { text: 'Стерто назавжди', reprintable: false, tone: 'gone' };

    if (state.current_stage === 'discarded') {
        return { text: UNIT_STAGE_LABELS.discarded, reprintable: false, tone: 'gone' };
    }

    if (state.assembled_at !== null) {
        const at = timeOf(state.assembled_at);
        return {
            text: at === null ? UNIT_STAGE_LABELS.assembled : `Зібрано о ${at}`,
            reprintable: true,
            tone: 'done',
        };
    }

    // Still paper: a number off the roll that nobody has put on a holder.
    if (state.current_stage === 'printed') {
        return { text: 'Не відскановано', reprintable: true, tone: 'idle' };
    }

    // Past this bench already, or sent back to it on a new pass. The row names
    // where the pack stands rather than calling it unscanned, and the label is
    // still reprintable — a scuffed sticker on a welded pack needs its number
    // back like any other.
    return { text: unitStageLabel(state.current_stage), reprintable: true, tone: 'done' };
}
