import type { DraftRow } from '@/api/orderDrafts.api';

import type { LocalDraft } from '../form/draftStore';
import { quantityOf } from '../form/quantity';
import { pieces } from '../words';

export interface DraftListRow {
    token: string;
    customer: string;
    due: string | null;
    /** «PRO-8S4P × 1 500, PRO-6S3P × 800», for the question before deleting. */
    items: string;
    lines: { article: string; quantity: string | undefined }[];
    total: number;
    at: string | null;
    /** The server holds it: deleting has to ask the server. */
    stored: boolean;
    /** The text on screen is only this browser's; why the server refused it, if it did. */
    only: boolean;
    refusal: string | null;
}

/** The server's one line of articles, read back into its rows. */
export const itemLines = (items: string): DraftListRow['lines'] =>
    items
        .split(', ')
        .filter((part) => part.trim() !== '')
        .map((part) => {
            const at = part.lastIndexOf(' × ');
            return at < 0
                ? { article: part, quantity: undefined }
                : { article: part.slice(0, at), quantity: part.slice(at + 3) };
        });

function fromBrowser(draft: LocalDraft, stored: boolean): DraftListRow {
    const { payload } = draft;
    const lines = payload.lines.map((line) => {
        const quantity = quantityOf(line.quantity);
        return {
            article: line.article,
            quantity: quantity === null ? undefined : pieces(quantity),
        };
    });
    return {
        token: payload.token,
        customer: payload.customer.trim(),
        due: payload.due || null,
        items: lines
            .map((line) => (line.quantity ? `${line.article} × ${line.quantity}` : line.article))
            .join(', '),
        lines,
        total: payload.lines.reduce((sum, line) => sum + (quantityOf(line.quantity) ?? 0), 0),
        at: payload.saved_at ?? null,
        stored,
        only: true,
        refusal: draft.state === 'refused' ? draft.reason : null,
    };
}

const moment = (at: string | null | undefined): number => (at ? Date.parse(at) || 0 : 0);

/** The server's drafts, and this browser's where it holds a newer text or the only one. */
export function draftRows(
    stored: readonly DraftRow[],
    local: readonly LocalDraft[],
): DraftListRow[] {
    const here = new Map(local.map((draft) => [draft.payload.token, draft]));
    const rows = stored.map((row): DraftListRow => {
        const copy = here.get(row.token);
        here.delete(row.token);
        if (copy && moment(copy.payload.saved_at) > moment(row.updated_at)) {
            return fromBrowser(copy, true);
        }
        return {
            token: row.token,
            customer: row.customer.trim(),
            due: row.due,
            items: row.items,
            lines: itemLines(row.items),
            total: row.total,
            at: row.updated_at,
            stored: true,
            only: false,
            refusal: null,
        };
    });
    for (const copy of here.values()) rows.push(fromBrowser(copy, false));
    return rows.sort((a, b) => moment(b.at) - moment(a.at));
}
