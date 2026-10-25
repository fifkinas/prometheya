/**
 * The norm balance in the floor's words («КЯ-5», 25.10.2026).
 *
 * The server sends the figure in days and its own sentence
 * (`Backend/services/norm_balance.py`, `balance_text`); these are the short
 * forms the board's column and the chart's axis need, written the way the
 * sentence writes them — the Ukrainian comma, a real minus, the sign always.
 */

const MINUS = '−';

/** «−0,4», «+1,2», «0» — one decimal unless asked otherwise. */
export function signed(value: number, digits = 1): string {
    const text = Math.abs(value).toFixed(digits).replace('.', ',');
    if (/^[0,]+$/.test(text)) return '0';
    return `${value < 0 ? MINUS : '+'}${text}`;
}

/** «−0,4 дня», «+1,0 дня», «0 днів» — a decimal is read in the genitive, as Ukrainian reads it. */
export function balanceDays(days: number): string {
    const number = signed(days);
    return `${number} ${number.includes(',') ? 'дня' : 'днів'}`;
}

/** The four tasks a norm counts, as the board names them. */
export const NORM_TASK_LABELS: Record<string, string> = {
    assembly: 'Збірка',
    welding: 'Зварювання',
    soldering: 'Паяння',
    testing: 'Перевірка',
};

/** The tone a balance is drawn in: short is a warning, ahead is good, even is plain. */
export function balanceTone(days: number): 'danger' | 'success' | 'muted' {
    if (Math.round(days * 10) === 0) return 'muted';
    return days < 0 ? 'danger' : 'success';
}
