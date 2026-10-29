/**
 * Shared kiosk classes. Sizing is deliberately larger than anywhere else in
 * the SPA — these screens are read from across an aisle and pressed with a
 * work glove.
 *
 * Since «СК-17» (29.10.2026) every size here is on the station scale in
 * index.css (`--text-st-*`, `--spacing-st-action`): it follows the screen's
 * shorter side between a floor and a ceiling, so the same tablet screen fills
 * a 1024×768 panel and a 1920×1080 monitor without a breakpoint and never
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

export const PRIMARY =
    'w-full max-w-[clamp(320px,52vmin,560px)] min-h-st-action rounded-2xl bg-accent px-6 text-st-title font-semibold text-on-accent transition-colors hover:bg-accent-hover active:scale-[0.97] disabled:opacity-50';

export const SECONDARY =
    'w-full max-w-[clamp(320px,52vmin,560px)] min-h-st-action rounded-2xl border-2 border-line-strong bg-surface px-6 text-st-header font-semibold text-ink-muted transition-colors hover:border-accent hover:text-accent-text active:scale-[0.97]';

// The two role squares sit side by side, so on a narrow screen each gets half
// the width — at a flat text-4xl «Паяльник» ran past its own square. Each is at
// most two fifths of the shorter side, so the pair, the greeting and the way
// back («Назад до QR») stand on one landscape screen together.
export const SQUARE_BASE =
    'flex aspect-square w-full max-w-[40vmin] flex-1 items-center justify-center rounded-3xl border-2 px-2 text-center text-st-title font-semibold transition-transform active:scale-95';
