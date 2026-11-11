/**
 * Shared kiosk classes. Sizing is deliberately larger than anywhere else in
 * the SPA — the station screens are read from across a bench and pressed with
 * a work glove.
 *
 * Born on the wall kiosk `/tablet`; moved here when that page was retired
 * («СК-9b», 11.11.2026). Only the quantity stepper outlived it, and
 * `stationStyles.ts` re-exports it under its station names.
 *
 * Since «СК-17» (29.10.2026) every size here is on the station scale in
 * index.css (`--text-st-*`, `--spacing-st-action`): it follows the screen's
 * shorter side between a floor and a ceiling, so the same screen fills a
 * 1024×768 panel and a 1920×1080 monitor without a breakpoint and never
 * outgrows the one screen it has (the kiosk does not scroll).
 */

// A hard `w-[180px]` with `text-6xl` inside it: on a tablet held in portrait the
// field pushed past its own card. A cap plus a face on the clamp scale keeps
// the digits legible from the aisle without ever overflowing.
// min-w-0 is load-bearing: an <input> carries an intrinsic width from its `size`
// attribute, so inside a flex row it refuses to shrink and pushes the stepper
// buttons off the screen instead.
export const KIOSK_INPUT =
    'w-full min-w-0 max-w-[clamp(180px,32vmin,340px)] rounded-2xl border-2 border-line-strong bg-surface px-3 py-[1.2vmin] text-center text-st-serial font-extrabold tabular-nums text-ink caret-accent transition-colors focus:border-accent';

export const ROUND_BUTTON =
    'size-st-action shrink-0 rounded-full border-2 border-line-strong bg-surface text-st-title font-semibold text-ink transition-colors hover:border-accent hover:text-accent-text active:scale-95 disabled:opacity-50';
