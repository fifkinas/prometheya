/**
 * Shared station classes (batch «З», 11.09.2026), in the manner of
 * TabletApp/screens/kioskStyles.ts: semantic tokens only, no hex outside
 * index.css.
 *
 * A station is a wall PC at a work table, read at arm's length over a pack on
 * the bench and pressed with a work glove, so the sizing is the kiosk's rather
 * than the office panel's. The ground stays `bg-canvas`: a station painting a
 * palette of its own would be the one screen on the floor whose green and red
 * meant something different from every other screen's.
 */

// The quantity stepper is the kiosk's, not a copy of it: the two screens are
// pressed by the same gloves, and two definitions would drift apart the first
// time one of them was tuned.
export {
    KIOSK_INPUT as QUANTITY_INPUT,
    ROUND_BUTTON as STEPPER_BUTTON,
} from '@/TabletApp/screens/kioskStyles';

/** The page: the whole monitor, a technical gutter and nothing more. */
export const STATION_ROOT =
    'flex min-h-dvh flex-col gap-4 bg-canvas px-3 py-3 text-ink sm:px-5 sm:py-4';

/**
 * The work area beside the instructions slot. A row from `lg` up, where a wall
 * monitor has the width for both; a column on anything narrower.
 */
export const STATION_BODY = 'flex flex-1 flex-col gap-4 lg:flex-row';
export const STATION_WORK = 'flex min-w-0 flex-1 flex-col gap-4';

/** A whole-screen state (locked, refused, not configured): one sentence, centred. */
export const STATE_SCREEN =
    'flex flex-1 flex-col items-center justify-center gap-6 px-2 text-center';
export const STATE_TITLE = 'max-w-[40ch] text-3xl font-semibold leading-tight text-ink';
export const STATE_TEXT = 'max-w-[60ch] text-xl leading-relaxed text-ink-muted';

/**
 * The serial of the last scan: the one figure a worker checks against the
 * label in their hand, so it is the largest thing on the screen. Tabular
 * digits keep a new number from shifting the line it replaces.
 */
export const FEEDBACK_SERIAL =
    'break-all text-5xl font-extrabold tracking-tight tnum transition-colors duration-300 sm:text-7xl';

/**
 * What a scan came to.
 *
 * `unbound` is its own tone and not a success: the stage was recorded, but
 * nobody was paid for it, and the worker who forgot to take the table has to
 * see that from the aisle.
 */
export type FeedbackTone = 'credited' | 'unbound' | 'refused' | 'idle';

export const TONE_TEXT: Record<FeedbackTone, string> = {
    credited: 'text-success',
    unbound: 'text-warning',
    refused: 'text-danger',
    idle: 'text-ink',
};

// The «ВТК» verdict. Filled, unlike the scan feedback: these are the two things
// on the screen that are pressed, and at the bench they are told apart by
// colour before the word is read.
const VERDICT_BUTTON =
    'flex min-h-32 flex-1 items-center justify-center rounded-3xl px-4 text-4xl font-semibold transition-transform active:scale-95 disabled:opacity-50';
export const VERDICT_OK = `${VERDICT_BUTTON} bg-success text-on-accent`;
export const VERDICT_DEFECT = `${VERDICT_BUTTON} bg-danger-solid text-white`;

/** One tap target in a pick-one list (a defect reason, a stage). */
export const CHOICE_BASE =
    'min-h-16 rounded-2xl border-2 px-4 py-3 text-left text-xl font-semibold transition-colors';
export const CHOICE_ON = 'border-accent bg-accent/10 text-ink';
export const CHOICE_OFF = 'border-line-strong bg-surface text-ink-muted hover:border-accent';
