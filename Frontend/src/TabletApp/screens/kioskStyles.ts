/**
 * Shared kiosk classes. Sizing is deliberately larger than anywhere else in
 * the SPA — these screens are read from across an aisle and pressed with a
 * work glove.
 */

// A hard `w-[180px]` with `text-6xl` inside it: on a tablet held in portrait the
// field pushed past its own card. A cap plus a smaller face on narrow screens
// keeps the digits legible from the aisle without ever overflowing.
// min-w-0 is load-bearing: an <input> carries an intrinsic width from its `size`
// attribute, so inside a flex row it refuses to shrink and pushes the stepper
// buttons off the screen instead.
export const KIOSK_INPUT =
    'w-full min-w-0 max-w-[180px] rounded-2xl border-2 border-line-strong bg-surface px-3 py-4 text-center text-5xl sm:text-6xl font-extrabold tabular-nums text-ink caret-accent transition-colors focus:border-accent';

export const ROUND_BUTTON =
    'h-16 w-16 sm:h-20 sm:w-20 shrink-0 rounded-full border-2 border-line-strong bg-surface text-3xl sm:text-4xl font-semibold text-ink transition-colors hover:border-accent hover:text-accent-text active:scale-95';

export const PRIMARY =
    'w-full max-w-[400px] rounded-2xl bg-accent px-6 py-6 text-2xl font-semibold text-on-accent transition-colors hover:bg-accent-hover active:scale-[0.97] disabled:opacity-50';

export const SECONDARY =
    'w-full max-w-[400px] rounded-2xl border-2 border-line-strong bg-surface px-6 py-5 text-xl font-semibold text-ink-muted transition-colors hover:border-accent hover:text-accent-text active:scale-[0.97]';

// The two role squares sit side by side, so on a narrow screen each gets half
// the width — at a flat text-4xl «Паяльник» ran past its own square.
export const SQUARE_BASE =
    'flex flex-1 items-center justify-center rounded-3xl border-2 px-2 text-center text-2xl sm:text-4xl font-semibold transition-transform active:scale-95';
