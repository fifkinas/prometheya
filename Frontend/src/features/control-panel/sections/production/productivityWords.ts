import type { ProductivityStage, WorkStage } from '@/api/productivity.api';

/** The words of «Люди → За період» and «Хто робив» («У-3»). */

export const STAGE_TITLES: Record<WorkStage, string> = {
    assembled: 'Збирання',
    welded: 'Зварювання',
    soldered: 'Паяння',
    testing: 'ВТК',
};

export const decimal = (n: number): string =>
    n.toLocaleString('uk-UA', { maximumFractionDigits: 1 });

/** «4,2» minutes a pack, or «—» under two intervals. */
export const tempoWords = (stage: ProductivityStage): string =>
    stage.tempo === null ? '—' : decimal(stage.tempo.median_seconds / 60);
