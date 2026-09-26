/**
 * The tempo in the floor's words («П-6»).
 *
 * The server sends seconds — the median between one person's consecutive
 * scans of a stage at one table, with breaks cut out by that same median
 * (`Backend/core/tempo.py`). These are the phrases every screen reads them
 * in, so the board, a person's day and the cabinet say one thing one way.
 */

export type TempoFamily = 'assembled' | 'welded' | 'soldered' | 'testing';

/** The four families: both testing verdicts are one, what a tester's hands did. */
export const TEMPO_FAMILY_LABELS: Record<TempoFamily, string> = {
    assembled: 'Збірка',
    welded: 'Зварювання',
    soldered: 'Паяння',
    testing: 'Перевірка',
};

/** «4,2 хв», «45 с» — one pack's time at the median. A decimal, since 4 and 4,9 differ by a fifth. */
export function tempoText(seconds: number): string {
    if (seconds < 60) return `${Math.round(seconds)} с`;
    return `${(seconds / 60).toFixed(1).replace('.', ',')} хв`;
}

/** «4,2 хв/шт» — the board's column and the article card. */
export function perPack(seconds: number): string {
    return `${tempoText(seconds)}/шт`;
}

/** «32 хв», «1 год 5 хв» — how long a break lasted. Whole minutes: a break is not timed to the second. */
export function spanText(seconds: number): string {
    const minutes = Math.round(seconds / 60);
    if (minutes < 60) return `${minutes} хв`;
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    return rest ? `${hours} год ${rest} хв` : `${hours} год`;
}
