import { createContext, useContext } from 'react';

/**
 * The whole-screen flash on every scan at a station («СК-14», the owner
 * 28.10.2026: green or red for a moment, so people know from the corner of
 * their eye whether the scan went through).
 *
 * A cue is what a screen says about one scan; the station page turns it into
 * an event and draws it once, over everything (`ScanFlash`). The cue is
 * raised where the scan's answer is already shown — `LastScanFeedback` on the
 * work screens, the homing hook and the unhomed screen on the bare
 * `/station` — so the card, the sound and the flash all answer the same
 * object, and nothing reads a scan twice.
 */

/**
 * Green for work recorded, red for a refusal, and since «Р-27p» (P-163 D4)
 * `neutral` for the printer's test label: neither work nor a refusal, so no
 * wash at all — only a card that says the scanner works.
 */
export type ScanFlashTone = 'accepted' | 'refused' | 'neutral';

/**
 * How long each flash lasts: a solid stretch, then the rest — a fade to
 * nothing for an accepted scan, a dimmed hold under the sentence for a
 * refused one — then the hold. An accepted scan is the common case and must
 * not slow the next one; a refusal has to be read, so it stays long enough
 * for that.
 *
 * «Р-27p» (P-163 D1, 26.11.2026): a refusal has an end again — solid 250 +
 * rest 1 750 + a trace held 6 000, eight seconds from the scan, then the card
 * and the trace leave together. The longest refusal is ≈ 20 words, read at
 * arm's length in 6–7 s; shorter and a worker who looked away for one
 * movement misses the red. The sentence stays in «Останнє сканування» after.
 * The neutral card stays four seconds. For the two cards that take a touch,
 * the solid stretch is also how long a touch is not yet listened to (D2).
 */
export const FLASH_TIMING: Record<
    ScanFlashTone,
    { solidMs: number; restMs: number; holdMs: number }
> = {
    accepted: { solidMs: 150, restMs: 600, holdMs: 0 },
    refused: { solidMs: 250, restMs: 1750, holdMs: 6000 },
    neutral: { solidMs: 250, restMs: 3750, holdMs: 0 },
};

/** The neutral card's two lines (P-163 D4): the scanner is fine, the label is no pack. */
export const NEUTRAL_TITLE = 'Сканер працює';
export const NEUTRAL_TEXT = 'Це тестова етикетка принтера, не виріб.';

export interface ScanFlashCue {
    tone: ScanFlashTone;
    /** The refusal's own sentence, drawn on the red; null for an accepted or neutral scan. */
    text: string | null;
}

export interface ScanFlashEvent extends ScanFlashCue {
    /** A new number per cue: the same refusal twice is two flashes. */
    id: number;
}

/**
 * Raise a flash, or take one down with null («Брак» clears a refusal that
 * is still on the glass). Outside a station page it does nothing (a card
 * tested alone).
 */
export type RaiseScanFlash = (cue: ScanFlashCue | null) => void;

const flashNowhere: RaiseScanFlash = () => undefined;

export const ScanFlashContext = createContext<RaiseScanFlash>(flashNowhere);

export function useScanFlash(): RaiseScanFlash {
    return useContext(ScanFlashContext);
}
