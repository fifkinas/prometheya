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

/**
 * The page («СК-17», 29.10.2026): exactly the viewport and never more — the
 * owner's one screen, which neither scrolls nor zooms. Three rows: the header,
 * the work, the actions. Every child names its row (`STATION_TOP`,
 * `STATION_MAIN`, `STATION_ACTIONS`), because an unplaced child would open an
 * implicit fourth row and push the actions off the glass. The one column is
 * `minmax(0, 1fr)`, so a long word inside cannot widen the page either.
 * `touch-none` here and `touch-pan-y` on each inner scroll box is the second
 * of the three no-zoom layers (`kioskViewport.ts`).
 */
export const STATION_ROOT =
    'grid h-dvh grid-cols-[minmax(0,1fr)] grid-rows-[auto_minmax(0,1fr)_auto] gap-[1.5vmin] overflow-hidden overscroll-none touch-none bg-canvas px-[2vmin] py-[1.5vmin] text-ink';
export const STATION_TOP = 'row-start-1 min-w-0';
export const STATION_MAIN = 'row-start-2 min-h-0 min-w-0';
/**
 * The work area of a station screen: the main row, with a right gutter the
 * width of the «Інструкції» edge tab, so the tab never sits on the tile or
 * the picture.
 */
export const STATION_WORK_MAIN = `${STATION_MAIN} pr-11`;
export const STATION_ACTIONS = 'row-start-3 flex min-w-0 flex-wrap items-stretch gap-[1.5vmin]';

/**
 * A box inside the work area that may hold more than fits — an order list,
 * the instruction sheet, the run's serials. It scrolls itself, and the finger
 * gets vertical panning back here (the page has none).
 */
export const STATION_SCROLL = 'min-h-0 overflow-y-auto overscroll-contain touch-pan-y';

/** A whole-screen state (locked, refused, not configured): one sentence, centred. */
export const STATE_SCREEN = `flex h-full flex-col items-center justify-center gap-[3vmin] px-2 text-center ${STATION_SCROLL}`;
export const STATE_TITLE = 'max-w-[40ch] text-st-title font-semibold text-ink';
export const STATE_TEXT = 'max-w-[60ch] text-st-body text-ink-muted';

/**
 * The serial of the last scan: the one figure a worker checks against the
 * label in their hand, so it is the largest thing on the screen. Tabular
 * digits keep a new number from shifting the line it replaces.
 */
export const FEEDBACK_SERIAL =
    'text-st-serial font-extrabold tracking-tight tnum transition-colors duration-300';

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

/** One tap target in a pick-one list (a defect reason, a stage). */
export const CHOICE_BASE =
    'min-h-[clamp(48px,7vmin,72px)] rounded-md border-2 px-4 py-2 text-left text-st-body font-semibold transition-colors';
export const CHOICE_ON = 'border-accent bg-accent/10 text-ink';
export const CHOICE_OFF = 'border-line-strong bg-surface text-ink-muted hover:border-accent';
