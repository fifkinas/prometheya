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

export type ScanFlashTone = 'accepted' | 'refused';

/**
 * How long each flash lasts: a solid stretch, then the rest — a fade to
 * nothing for an accepted scan, a dimmed hold under the sentence for a
 * refused one. An accepted scan is the common case and must not slow the
 * next one; a refusal has to be read, so it stays long enough for that.
 */
export const FLASH_TIMING: Record<ScanFlashTone, { solidMs: number; restMs: number }> = {
    accepted: { solidMs: 150, restMs: 600 },
    refused: { solidMs: 250, restMs: 1500 },
};

export interface ScanFlashCue {
    tone: ScanFlashTone;
    /** The refusal's own sentence, drawn on the red; null for an accepted scan. */
    text: string | null;
}

export interface ScanFlashEvent extends ScanFlashCue {
    /** A new number per cue: the same refusal twice is two flashes. */
    id: number;
}

/** Raise a flash. Outside a station page it does nothing (a card tested alone). */
export type RaiseScanFlash = (cue: ScanFlashCue) => void;

const flashNowhere: RaiseScanFlash = () => undefined;

export const ScanFlashContext = createContext<RaiseScanFlash>(flashNowhere);

export function useScanFlash(): RaiseScanFlash {
    return useContext(ScanFlashContext);
}
