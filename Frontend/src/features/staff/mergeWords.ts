import type { MergeCard, MergePreview, SignInState } from '@/api/staff.api';

/**
 * The words «Об’єднання карток» builds from the server's counts (P-159
 * amendment 2, S2): kept apart from the modal so the component file exports
 * components only.
 */

/** The number a sentence names a card by: its payroll number, or its id without one. */
export function cardNumber(card: Pick<MergeCard, 'id' | 'unique_code'>): string {
    return card.unique_code?.trim() || String(card.id);
}

function day(iso: string | null): string | null {
    if (!iso) return null;
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return null;
    return d.toLocaleDateString('uk-UA', { day: '2-digit', month: '2-digit', year: 'numeric' });
}

/** E4: the row «Вхід», booleans and counts only. */
export function signInLines(state: SignInState): string[] {
    return [
        `пароль - ${state.password ? 'є' : 'немає'}`,
        `Telegram - ${state.telegram ? 'прив’язано' : 'ні'}`,
        `довірених телефонів - ${String(state.trusted_phones)}`,
        `останній вхід - ${day(state.last_seen) ?? 'не було'}`,
    ];
}

/** One line of «Що буде з записами», from the server's counts. */
export function tableLine(line: MergePreview['tables'][number]): string {
    const parts: string[] = [];
    if (line.moved) parts.push(`перенесено ${String(line.moved)}`);
    if (line.voided) parts.push(`скасовано ${String(line.voided)}`);
    if (line.aside) parts.push(`відкладено ${String(line.aside)}`);
    if (line.dropped) parts.push(`стерто ${String(line.dropped)}`);
    return `${line.label}: ${parts.join(', ') || 'без змін'}`;
}
