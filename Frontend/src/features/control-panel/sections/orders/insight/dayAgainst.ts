import type { DayAgainst } from './trendWords';

/**
 * What «Сьогодні» stands against, everywhere it is drawn («ЗВ-13»).
 *
 * `last_worked`: the last day the plant worked, named («до суботи, 12.12»), so
 * a Monday is not compared with an empty Sunday. `yesterday`: the calendar's
 * yesterday («до вчора»). The server sends both; this line is the whole choice.
 */
export const DAY_AGAINST: DayAgainst = 'last_worked';
