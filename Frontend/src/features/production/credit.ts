import type { MyProduction } from '@/api/authService';
import type { DayCredit } from '@/api/production.api';
import { formatFullDate } from '@/lib/date';

/**
 * The net count in words («КЯ-3», 25.10.2026), for the board and the phone.
 *
 * The rule itself is the server's (`core/credit.py`); these only write the
 * figures it sends — the board's «Зараховано» cell and its tooltip, and the
 * phone's «брак −1» / «переробка +1» lines.
 */

const CREDIT_TASKS = [
    ['assembly', 'Збирання'],
    ['welding', 'Зварювання'],
    ['soldering', 'Паяння'],
    ['testing', 'ВТК'],
] as const;

/** The day's net across every task: what the norm bar is drawn from. */
export function creditTotal(credit: DayCredit): number {
    return CREDIT_TASKS.reduce((sum, [task]) => sum + credit[task], 0);
}

/** «−1» with a real minus: a hyphen before a figure reads as a dash. */
export const signed = (value: number) => (value < 0 ? `−${-value}` : String(value));

/** The board's tooltip: per task, then how many redos and debits went into the figure. */
export function creditTitle(credit: DayCredit): string {
    const parts: string[] = CREDIT_TASKS.filter(([task]) => credit[task] !== 0).map(
        ([task, label]) => `${label} ${signed(credit[task])}`,
    );
    if (credit.redos > 0) parts.push(`переробка +${credit.redos}`);
    if (credit.debits > 0) parts.push(`брак −${credit.debits}`);
    return `Перші сканування і переробки, мінус знайдений за день брак у роботі цієї людини${
        parts.length ? `: ${parts.join(' · ')}` : ''
    }`;
}

/** The task a phone credit line is about, as the phone names it. */
export const CREDIT_TASK_WORDS: Record<string, string> = {
    assembly: 'збирання',
    welding: 'зварювання',
    soldering: 'паяння',
    testing: 'ВТК',
};

// `en-CA` for its YYYY-MM-DD shape only, as in `todayKyivISO`.
const KYIV_DAY = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Europe/Kyiv',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
});

/** «26.10.2026» — the Kyiv day of a moment. */
export const kyivDate = (iso: string) => formatFullDate(KYIV_DAY.format(new Date(iso)));

export type CreditLine = NonNullable<MyProduction['credit']>[number];

/** «брак −1 (знайдено 26.10.2026)» / «переробка +1» — the owner's words for the two lines. */
export function creditLineText(line: CreditLine): string {
    return line.kind === 'debit' ? `брак −1 (знайдено ${kyivDate(line.at)})` : 'переробка +1';
}
