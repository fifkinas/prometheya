/**
 * Refused scans in the floor's words («СК-2», 05.10.2026).
 *
 * The server counts a refusal by its class (`Backend/services/scan_refusals.py`
 * `REASONS`) and the words are kept here, beside the screens that read them.
 * One line per table, the most frequent class first and a tie in the server's
 * order: «відмов сьогодні: 6 — дублікат 3, не той етап 2, бейдж не діє 1».
 */
import type { TableRefusals } from '@/api/refusals.schema';

/** The server's order — what stands first when two counts are equal. */
export const REFUSAL_REASONS = [
    'duplicate',
    'stage',
    'defect',
    'label',
    'table',
    'badge',
    'rate',
    'other',
] as const;

export const REFUSAL_WORDS: Record<(typeof REFUSAL_REASONS)[number], string> = {
    duplicate: 'дублікат',
    stage: 'не той етап',
    defect: 'у браку або списаний',
    label: 'хибний номер',
    table: 'стіл недоступний',
    badge: 'бейдж не діє',
    rate: 'забагато сканів',
    other: 'інше',
};

/** One class in the floor's words; a class this file does not know yet is «інше». */
export function refusalWord(reason: string): string {
    return reason in REFUSAL_WORDS
        ? REFUSAL_WORDS[reason as keyof typeof REFUSAL_WORDS]
        : REFUSAL_WORDS.other;
}

/** Said where the count would stand when Redis cannot answer — never a zero. */
export const REFUSALS_UNAVAILABLE =
    'Відмови не прочитано: лічильник (Redis) не відповідає. Сканування працюють як завжди.';

/**
 * «дублікат 3, не той етап 2» — the classes that happened, the most first.
 * A class the server adds before this file learns it is counted as «інше».
 */
export function refusalBreakdown(byReason: Record<string, number>): string {
    const merged = new Map<string, number>();
    for (const [reason, n] of Object.entries(byReason)) {
        if (n <= 0) continue;
        const word = reason in REFUSAL_WORDS ? reason : 'other';
        merged.set(word, (merged.get(word) ?? 0) + n);
    }
    const rank = (reason: string) => REFUSAL_REASONS.indexOf(reason as never);
    return [...merged.entries()]
        .sort(([a, x], [b, y]) => y - x || rank(a) - rank(b))
        .map(([reason, n]) => `${REFUSAL_WORDS[reason as keyof typeof REFUSAL_WORDS]} ${n}`)
        .join(', ');
}

/**
 * Today's line under one table, or null when there is nothing to say: a quiet
 * table draws no «0», and a server that predates the count sends no block.
 */
export function refusalLine(
    counts: TableRefusals | null | undefined,
): { text: string; unavailable: boolean } | null {
    if (!counts) return null;
    if (!counts.available) return { text: REFUSALS_UNAVAILABLE, unavailable: true };
    if (counts.total <= 0) return null;
    return {
        text: `відмов сьогодні: ${counts.total} — ${refusalBreakdown(counts.by_reason)}`,
        unavailable: false,
    };
}
