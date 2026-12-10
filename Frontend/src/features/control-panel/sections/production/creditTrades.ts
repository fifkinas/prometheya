/**
 * The words and filters the two credit dialogs share: «Зарахувати іншому» for
 * one scan («КЯ-4») and «Нічиї скани» for a run of them («КЯ-13»).
 */

import { eventStageLabel } from '@/features/production/stageLabels';

export type Trade = 'all' | 'welding' | 'soldering';

export const TRADES: { value: Trade; label: string }[] = [
    { value: 'all', label: 'Усі' },
    { value: 'welding', label: 'Зварники' },
    { value: 'soldering', label: 'Паяльщики' },
];

/** The trade a scan of this stage is the work of, for the filter's first value. */
export const tradeOf = (stage: string): Trade =>
    stage === 'welded' ? 'welding' : stage === 'soldered' ? 'soldering' : 'all';

/** A run's trade: the one its scans share, else every trade. */
export function tradeOfStages(stages: Record<string, number>): Trade {
    const trades = new Set(Object.keys(stages).map(tradeOf));
    const [only] = [...trades];
    return trades.size === 1 && only !== undefined ? only : 'all';
}

/** The reason as the server will store it: whitespace collapsed, ends trimmed. */
export const cleanReason = (text: string) => text.trim().replace(/\s+/g, ' ');

export const normalise = (text: string) => text.trim().toLocaleLowerCase('uk');

/** «Зварено 13, Спаяно 2» — what a run's scans were («КЯ-13»). */
export function stagesLine(stages: Record<string, number>): string {
    return Object.entries(stages)
        .map(([stage, n]) => `${eventStageLabel(stage)} ${n}`)
        .join(', ');
}
