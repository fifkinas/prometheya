import type { OrderItem, OrderTruck } from '@/api/orders.api';
import type { RegisterTruck, TruckCorrection, TruckLine, VoidedLine } from '@/api/shipments.api';

import { kyivClock, kyivISODate } from '../../production/kyivClock';

/**
 * «Змінити відправку» as arithmetic («ЗВ-11»): what the truck carries, what
 * the form asks for instead, and the one body that says the difference.
 *
 * The server decides everything that can be refused (more than is owed, more
 * than the shelf holds, a time before the order); here is only what it would
 * refuse for reasons the form already knows, so that the button says what it
 * will do before it is pressed.
 */

/** What the correction needs of a truck; a truck of the register is one as it is. */
export interface EditedTruck extends Pick<RegisterTruck, 'sent_at' | 'waybill_number' | 'note'> {
    rows: Pick<TruckLine, 'battery_id' | 'article' | 'quantity'>[];
}

/**
 * The same truck as the order's own page has it: there the voided rows stand
 * among the live ones, and a row names the order's item and not the battery.
 */
export function truckOfOrder(truck: OrderTruck, items: readonly OrderItem[]): EditedTruck {
    return {
        sent_at: truck.sent_at,
        waybill_number: truck.waybill_number,
        note: truck.note,
        rows: truck.rows.flatMap((row) => {
            const item = items.find((one) => one.item_id === row.item_id);
            return item && row.voided_at === null
                ? [{ battery_id: item.battery_id, article: row.article, quantity: row.quantity }]
                : [];
        }),
    };
}

/** One article of the truck, beside what it carries now. */
export interface TruckArticle {
    battery_id: number;
    article: string;
    /** Pieces on the truck now, its voided rows left out; 0 for an article to be added. */
    was: number;
}

export interface TruckForm {
    /** By battery, as typed: «1 900»; a field left empty is not a count. */
    counts: Record<number, string>;
    /** YYYY-MM-DD and HH:MM, in the plant's time. */
    day: string;
    time: string;
    waybill: string;
    note: string;
    reason: string;
}

/** The truck's live rows by article: one article may stand on it in two rows. */
export function truckArticles(truck: Pick<EditedTruck, 'rows'>): TruckArticle[] {
    const byBattery = new Map<number, TruckArticle>();
    for (const row of truck.rows) {
        const known = byBattery.get(row.battery_id);
        if (known) known.was += row.quantity;
        else {
            byBattery.set(row.battery_id, {
                battery_id: row.battery_id,
                article: row.article,
                was: row.quantity,
            });
        }
    }
    return [...byBattery.values()];
}

/** The form as it opens: exactly the truck. */
export function truckForm(truck: EditedTruck): TruckForm {
    return {
        counts: Object.fromEntries(
            truckArticles(truck).map((line) => [line.battery_id, line.was.toLocaleString('uk-UA')]),
        ),
        day: truck.sent_at ? kyivISODate(truck.sent_at) : '',
        time: truck.sent_at ? kyivClock(truck.sent_at) : '',
        waybill: truck.waybill_number ?? '',
        note: truck.note ?? '',
        reason: '',
    };
}

/** «1 900» → 1900; an empty field or one without a digit is no count at all, not a zero. */
export function typedCount(text: string): number | null {
    const digits = text.replace(/\D/g, '');
    return digits === '' ? null : Number(digits);
}

export interface ChangedRow extends TruckArticle {
    now: number;
}

/** The articles whose count the form asks to be another one. */
export function changedRows(
    articles: readonly TruckArticle[],
    counts: TruckForm['counts'],
): ChangedRow[] {
    return articles.flatMap((line) => {
        const now = typedCount(counts[line.battery_id] ?? '');
        return now === null || now === line.was ? [] : [{ ...line, now }];
    });
}

/**
 * The most of an article this truck can carry: what is on it, and what the
 * shelf and the order still let onto a truck (`sendable`, the server's own
 * smaller of the two). Null while the order is not read yet.
 */
export function truckCap(
    was: number,
    item: Pick<OrderItem, 'sendable' | 'on_shelf' | 'remaining'> | undefined,
): number | null {
    if (item === undefined) return null;
    const more = item.sendable ?? Math.min(item.on_shelf ?? 0, item.remaining ?? 0);
    return was + Math.max(0, more);
}

export interface TruckChange {
    rows: ChangedRow[];
    timeChanged: boolean;
    waybillChanged: boolean;
    noteChanged: boolean;
    /** Counts and the time are corrected with a reason; the waybill and the note need none. */
    needsReason: boolean;
    /** A field without a count in it: nothing is sent until it has one. */
    blank: number[];
    /** Every count is zero: that is a cancellation, which has its own button. */
    emptied: boolean;
    /** What to send, or null while there is nothing to send or the form is not whole. */
    body: TruckCorrection | null;
}

export function truckChange(
    truck: EditedTruck,
    form: TruckForm,
    articles: readonly TruckArticle[] = truckArticles(truck),
): TruckChange {
    const rows = changedRows(articles, form.counts);
    const blank = articles
        .filter((line) => typedCount(form.counts[line.battery_id] ?? '') === null)
        .map((line) => line.battery_id);
    const opened = truckForm(truck);
    // To the minute, as the server compares it: the form never shows the seconds.
    const timeChanged = form.day !== opened.day || form.time !== opened.time;
    const waybillChanged = form.waybill.trim() !== opened.waybill.trim();
    const noteChanged = form.note.trim() !== opened.note.trim();
    const needsReason = rows.length > 0 || timeChanged;
    const after = new Map(rows.map((row) => [row.battery_id, row.now]));
    const emptied =
        rows.length > 0 && articles.every((line) => (after.get(line.battery_id) ?? line.was) === 0);

    const reason = form.reason.trim();
    const nothing = !needsReason && !waybillChanged && !noteChanged;
    const whole =
        blank.length === 0 &&
        !emptied &&
        form.day !== '' &&
        form.time !== '' &&
        (!needsReason || reason !== '');
    return {
        rows,
        timeChanged,
        waybillChanged,
        noteChanged,
        needsReason,
        blank,
        emptied,
        body:
            nothing || !whole
                ? null
                : {
                      items: rows.map((row) => ({ battery_id: row.battery_id, count: row.now })),
                      ...(timeChanged ? { sent_at: `${form.day}T${form.time}` } : {}),
                      ...(needsReason ? { reason } : {}),
                      ...(waybillChanged ? { waybill_number: form.waybill.trim() || null } : {}),
                      ...(noteChanged ? { note: form.note.trim() || null } : {}),
                  },
    };
}

/** `VOID_PREFIX` of `services/shipment_edit.py`: a corrected count opens its reason with it. */
const CORRECTION = 'Виправлення: ';

/**
 * Why a row is crossed out: its count was corrected, or its sending was
 * cancelled. The same voided row says both, and only the reason tells them
 * apart.
 */
export function voidedWhy(row: Pick<VoidedLine, 'void_reason'>): {
    corrected: boolean;
    reason: string;
} {
    const text = row.void_reason ?? '';
    return text.startsWith(CORRECTION)
        ? { corrected: true, reason: text.slice(CORRECTION.length) }
        : { corrected: false, reason: text };
}
