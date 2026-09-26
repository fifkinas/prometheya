/**
 * How long something has stood, in the words the floor uses («П-2»).
 *
 * Whole units, rounded down: «3 дн» for a pack that has stood three days and
 * a half is what a brigadier walking to the rack expects, and the list behind
 * the figure has the exact moments. Under an hour is one phrase, because
 * minutes on a rack are noise.
 */

const HOUR_MS = 60 * 60 * 1000;
const DAY_MS = 24 * HOUR_MS;

export function ageText(iso: string | null | undefined, now: number = Date.now()): string | null {
    if (!iso) return null;
    const then = new Date(iso).getTime();
    if (Number.isNaN(then)) return null;
    const elapsed = Math.max(0, now - then);
    if (elapsed < HOUR_MS) return 'менше години';
    if (elapsed < DAY_MS) return `${Math.floor(elapsed / HOUR_MS)} год`;
    return `${Math.floor(elapsed / DAY_MS)} дн`;
}

/** «+4 хв», «+1 год 20 хв», «+2 дн» — the time a step took, for a pack's history. */
export function stepText(seconds: number): string {
    if (seconds < 60) return `+${seconds} с`;
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `+${minutes} хв`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) {
        const rest = minutes % 60;
        return rest ? `+${hours} год ${rest} хв` : `+${hours} год`;
    }
    return `+${Math.floor(hours / 24)} дн`;
}
