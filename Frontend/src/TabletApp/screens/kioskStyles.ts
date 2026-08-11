/**
 * Shared kiosk classes. Sizing is deliberately larger than anywhere else in
 * the SPA — these screens are read from across an aisle and pressed with a
 * work glove.
 */

export const NAV_BUTTON =
    'absolute top-6 z-50 rounded-2xl border-2 border-line-strong bg-surface px-8 py-4 text-xl font-bold uppercase text-ink transition-colors hover:border-accent hover:text-accent-text active:scale-[0.96]';

export const KIOSK_INPUT =
    'w-[180px] rounded-2xl border-2 border-line-strong bg-surface px-3 py-4 text-center text-6xl font-extrabold tabular-nums text-ink caret-accent transition-colors focus:border-accent';

export const ROUND_BUTTON =
    'h-20 w-20 shrink-0 rounded-full border-2 border-line-strong bg-surface text-4xl font-black text-ink transition-colors hover:border-accent hover:text-accent-text active:scale-95';

export const PRIMARY =
    'w-full max-w-[400px] rounded-2xl bg-accent px-6 py-6 text-2xl font-black uppercase tracking-widest text-on-accent transition-colors hover:bg-accent-hover active:scale-[0.97] disabled:opacity-50';

export const SECONDARY =
    'w-full max-w-[400px] rounded-2xl border-2 border-line-strong bg-surface px-6 py-5 text-xl font-bold uppercase tracking-wide text-ink-muted transition-colors hover:border-accent hover:text-accent-text active:scale-[0.97]';

export const SQUARE_BASE =
    'flex flex-1 items-center justify-center rounded-3xl border-2 text-4xl font-black uppercase transition-transform active:scale-95';
