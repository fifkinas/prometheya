/**
 * Words the phone cabinet («Р-27» pass 2) shares between its cards, kept out
 * of the component files so fast refresh keeps working on them.
 */

export { DONE_WORDS } from '@/lib/doneWords';

const WEEKDAYS = ['Нд', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'];

/** «Пт, 06.11» from an ISO date, read as a calendar day (no timezone shift). */
export function shortDay(iso: string): string {
    const [y, m, d] = iso.split('-').map(Number);
    if (!y || !m || !d) return iso;
    const weekday = WEEKDAYS[new Date(Date.UTC(y, m - 1, d)).getUTCDay()] ?? '';
    return `${weekday}, ${String(d).padStart(2, '0')}.${String(m).padStart(2, '0')}`;
}

/** «1 зміна», «3 зміни», «6 змін». */
export function shiftsWord(n: number): string {
    const tens = n % 100;
    const ones = n % 10;
    if (tens >= 11 && tens <= 14) return `${n} змін`;
    if (ones === 1) return `${n} зміна`;
    if (ones >= 2 && ones <= 4) return `${n} зміни`;
    return `${n} змін`;
}
