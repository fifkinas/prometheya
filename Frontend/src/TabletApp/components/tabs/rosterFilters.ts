import { TRADE_GROUPS } from '@/lib/roles';

/**
 * The chips over «Групи посад», and nothing about who is in them.
 *
 * Membership used to be six spec keys written out in the attendance tab, which
 * meant a post a director invented — the very thing «Довідник посад» exists for
 * — could not be management however it was set up, and landed under «Інші»
 * beside the packers. The trades come from TRADE_GROUPS, shared with the output
 * picker; management comes from the server, on the people themselves.
 *
 * In a module of its own since «Л-3»: below `md` the rail these live in is
 * hidden and the same chips are drawn inside the filters sheet. Two copies of
 * the list that decides what a foreman may see is how two screens start
 * disagreeing about who counts as management.
 */
export const MACRO_CATS = [
    { key: 'MANAGEMENT', label: 'Керівництво' },
    ...TRADE_GROUPS.map((group) => ({ key: group.key, label: group.peopleLabel })),
    { key: 'WORKERS', label: 'Інші' },
];

// min-h-11: these are tapped with gloves on all shift; 34px was the smallest
// target on the whole tablet (live-browser pass, 26.08.2026).
export const chipBase =
    'inline-flex min-h-11 shrink-0 cursor-pointer items-center rounded-full border px-4 py-1.5 text-sm font-semibold transition-colors duration-100';
export const chipSelected = 'border-accent/30 bg-accent/10 text-accent-text';
export const chipIdle = 'border-line text-ink-muted hover:text-ink';
