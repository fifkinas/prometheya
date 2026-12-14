import type { ProductivityStage, WorkStage } from '@/api/productivity.api';

/** The words of «Люди → За період» and «Хто робив» («У-3»). */

export const STAGE_TITLES: Record<WorkStage, string> = {
    assembled: 'Збирання',
    welded: 'Зварювання',
    soldered: 'Паяння',
    testing: 'ВТК',
};

/**
 * A figure a person reads at a glance («У-3b», P-202): whole from ten up, one
 * decimal below ten, grouped by `uk-UA` («564», «7,5», «3 385»). A count of
 * packs is whole anyway, so the same helper groups it.
 */
export const plainNumber = (n: number): string =>
    n.toLocaleString('uk-UA', { maximumFractionDigits: Math.abs(n) >= 10 ? 0 : 1 });

/** Packs an hour of work at the median, or null under two intervals. */
export const packsAnHour = (stage: ProductivityStage): number | null =>
    stage.tempo === null ? null : 3600 / Math.max(stage.tempo.median_seconds, 1);

/** «200», or null when there is no tempo to say. */
export const perHourWords = (stage: ProductivityStage): string | null => {
    const perHour = packsAnHour(stage);
    return perHour === null ? null : plainNumber(perHour);
};

/** The cell's words with no tempo: no dash glyph, and the reason on hover. */
export const NO_TEMPO = 'мало даних';
export const NO_TEMPO_TITLE = 'Темп рахується від двох сканувань підряд';

/** The column's header, the same on both screens and in the sheet's words. */
export const PER_HOUR_HEADER = 'За годину роботи';
