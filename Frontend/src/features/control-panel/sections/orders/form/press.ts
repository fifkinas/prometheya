import type { OrderCheck } from '@/api/orders.api';
import { formatStartDate } from '@/lib/date';

import { pieces } from '../words';

/** The press of the order form and what it sends («У-9a», P-167 D3, D5, D7). */

/** D3: the plant is asked this long after the last change of a line or of the term. */
export const CHECK_DELAY_MS = 600;

/**
 * One press, one order (P-167 D7): the form's own UUID, sent with `POST
 * /orders`. `crypto.randomUUID` exists only in a secure context, and the
 * plant's panel has been opened over plain http before — so the fallback
 * builds a version-4 UUID from `getRandomValues`, which every context has.
 */
export function mintToken(): string {
    if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = ((bytes[6] ?? 0) & 0x0f) | 0x40;
    bytes[8] = ((bytes[8] ?? 0) & 0x3f) | 0x80;
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

/**
 * The one line the press carries above itself when the date part of the
 * answer («Завод відповідає») warns, so an order is never placed past a term warning nobody
 * has seen — the card on a wide screen sits right under the answer and may
 * cover it, the bar on a phone always does. Built from the same answer and the
 * same two tests `PlantAnswer` draws its warnings by: the plant cannot make the
 * term, else other orders slip past theirs. Nothing for a short shelf (the
 * danger label says it), no answer yet, or no term.
 */
export type TermWarning = { kind: 'cannot'; due: string } | { kind: 'late'; ids: number[] };

export function termWarning(check: OrderCheck | null, due: string | null): TermWarning | null {
    const eta = check?.eta;
    if (eta?.state !== 'estimate' || due === null) return null;
    if (eta.at > due) return { kind: 'cannot', due };
    const late = check?.queue?.late ?? [];
    if (late.length === 0) return null;
    return { kind: 'late', ids: late.map((order) => order.id) };
}

export function pressLabel({
    editing,
    continuing = false,
    short,
    total,
    due,
    lines,
    phone,
}: {
    editing: boolean;
    /** «ЗВ-7»: the correction of a shipped order returns it to work. */
    continuing?: boolean;
    short: boolean;
    total: number;
    due: string | null;
    lines: number;
    phone: boolean;
}): string {
    if (continuing) return 'Повернути в роботу';
    if (editing) return 'Зберегти зміни';
    if (lines === 0) return 'Розмістити замовлення';
    if (short) return `Розмістити попри нестачу: ${pieces(total)} шт`;
    if (phone) return `Розмістити: ${pieces(total)} шт`;
    return `Розмістити замовлення: ${pieces(total)} шт${due ? ` до ${formatStartDate(due)}` : ''}`;
}
