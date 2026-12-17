import { formatFullDate } from '@/lib/date';
import { plural } from '@/lib/plural';

/**
 * Where somebody's trial stands, as the screens print it — batch «Э»
 * (owner, 17.10.2026).
 *
 * The numbers come from the server, which counts them with the very query the
 * night uses (`services/trainee_stage.py`). Nothing here counts anything: a
 * second copy of the rule on a screen would one day say «день 5 з 5» about
 * somebody the night does not think has finished.
 */

/** What the roster carries per trainee (`trial` on the management roster). */
export interface TrialProgress {
    days: number;
    required: number;
    /** ISO dates of the counted days, oldest first. */
    dates: string[];
    since: string | null;
    /** The day the current stage was set by «Продовжити стажування», or null. */
    extended_on: string | null;
    reason: string | null;
    /** The stage has ended and the question is waiting for an answer. */
    waiting: boolean;
}

/** «Продовжити стажування»: by how many marked days, and why. */
export interface TrialExtension {
    days: number;
    reason: string;
}

// The form's bounds — the service's (`trainee_promotions.EXTENSION_MAX_DAYS`
// and `REASON_MAX_LENGTH`), which answer the same numbers in words if a
// screen ever drifts from them.
export const EXTENSION_MIN_DAYS = 1;
export const EXTENSION_MAX_DAYS = 30;
export const REASON_MAX_LENGTH = 120;

/** «2026-10-13» → «13.10» — the marked days, short, because there are several. */
export function dayAndMonth(iso: string): string {
    const [, month, day] = iso.split('-');
    return day && month ? `${day}.${month}` : iso;
}

/** «3 з 5» — the tablet's row, where the name already says who. */
export function trialCount(days: number, required: number): string {
    return `${days} з ${required}`;
}

/**
 * The card's line: «Стажування: день 3 з 5 — відмічені 13.10, 14.10, 16.10».
 *
 * Zero days says so in words («жодного відміченого дня») rather than
 * «день 0», which reads like a counter that broke. After an extension the
 * line names the day it was given and why: «· продовжено 20.10.2026: …».
 *
 * `startedOn`, when the card may show it, folds the internship's start into
 * the same line — «Стажування: з 14.10.2026, день 3 з 5 — …» — so the card
 * never carries two lines that both begin «Стажування:».
 */
export function trialLine(progress: TrialProgress, startedOn?: string | null): string {
    const count = trialCount(progress.days, progress.required);
    if (progress.waiting) {
        return startedOn
            ? `Стажування: з ${formatFullDate(startedOn)}, закінчилось (${count}) - чекає на рішення`
            : `Стажування закінчилось (${count}) - чекає на рішення`;
    }
    const lead = startedOn ? `Стажування: з ${formatFullDate(startedOn)}, ` : 'Стажування: ';
    const head =
        progress.days === 0
            ? `${lead}0 з ${progress.required} - жодного відміченого дня`
            : `${lead}день ${count} - відмічені ${progress.dates.map(dayAndMonth).join(', ')}`;
    return head + extensionNote(progress);
}

/** «· продовжено 20.10.2026: Мало практики», or nothing when the stage is the post's own. */
export function extensionNote(progress: TrialProgress): string {
    if (!progress.extended_on) return '';
    const reason = progress.reason ? `: ${progress.reason}` : '';
    return ` · продовжено ${formatFullDate(progress.extended_on)}${reason}`;
}

/** «3 робочі дні» — the answer's own wording. */
export function workingDays(n: number): string {
    return `${n} ${plural(n, 'робочий день', 'робочі дні', 'робочих днів')}`;
}

/**
 * What the extension form is still missing, in a sentence — or the extension
 * itself. The button that stays grey is never grey without a reason on screen.
 */
export function readExtension(
    daysText: string,
    reason: string,
): { extension: TrialExtension; problem: null } | { extension: null; problem: string } {
    const days = Number(daysText);
    if (!Number.isInteger(days) || days < EXTENSION_MIN_DAYS || days > EXTENSION_MAX_DAYS) {
        return {
            extension: null,
            problem: `Кількість днів - ціле число від ${EXTENSION_MIN_DAYS} до ${EXTENSION_MAX_DAYS}.`,
        };
    }
    const text = reason.trim();
    if (!text) {
        return {
            extension: null,
            problem: 'Вкажіть причину - вона піде в журнал і в повідомлення.',
        };
    }
    if (text.length > REASON_MAX_LENGTH) {
        return { extension: null, problem: `Причина - не довше ${REASON_MAX_LENGTH} символів.` };
    }
    return { extension: { days, reason: text }, problem: null };
}
