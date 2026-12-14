import type { Direction } from './trendWords';

/** Growth, a fall and neither in colour; the arrow and the word stand beside it. */
export const TREND_TINT: Record<Direction, { box: string; text: string }> = {
    up: { box: 'bg-success/15', text: 'text-success' },
    down: { box: 'bg-danger/15', text: 'text-danger' },
    none: { box: 'bg-ink/8', text: 'text-ink-muted' },
};
