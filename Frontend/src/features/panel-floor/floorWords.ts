import type { FloorTable } from '@/api/floor.api';
import { count } from '@/features/panel-overview/overviewWords';

/**
 * The partner's floor in words («ЗВ-4»), apart from the components so a
 * screen and its test read the same helpers.
 */

/**
 * Below this zoom a table's two small lines (the sitter and the count,
 * «спаяно 46») are drawn under 9 px — 11 px lines scaled by 0.8 — and stop
 * being read. There the plan keeps one line and the switch «Імена · Штуки»
 * says which.
 */
export const TWO_LINES_MIN_SCALE = 0.8;

export type FloorLine = 'names' | 'counts';

/** «спаяно 46», or null when the table made nothing today. */
export const madeWords = (table: Pick<FloorTable, 'made' | 'made_word'>): string | null =>
    table.made_word && table.made > 0 ? `${table.made_word} ${count(table.made)}` : null;

/** «44,4» — a quantity as a person writes it. */
export const quantityWords = (n: number): string =>
    n.toLocaleString('uk-UA', { maximumFractionDigits: 4 });
