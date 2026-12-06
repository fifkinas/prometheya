import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { z } from 'zod';

import type { SessionCheck } from '@/api/foreman.api';
import { FULL_LINE, OrderRouteSchema, type OrderRoute } from '@/api/orders.api';
import { foremanKeys } from '@/api/queryKeys';

import type { Line } from './entry';

/**
 * Nothing typed is lost («У-9a» wave 2, P-167 D7): the NEW-order form is
 * written to `localStorage` under `orders:draft:{worker_pk}` on every change —
 * the fields, the lines, the one-press token and the time.
 *
 * Every access sits in try/catch: a private window, a full or a refused store
 * leaves the form working, only without the draft — and the form then stops
 * promising one. A draft older than 14 days is dropped on read. «Виправити»
 * keeps none: a stale local copy laid over a changed order is the danger
 * there. Cleared after the placement and by «Почати з чистого», never after a
 * refusal (invariant 29: the order was not placed, the typing must survive).
 */

export const DRAFT_MAX_AGE_MS = 14 * 24 * 60 * 60 * 1000;

export const draftKey = (owner: string): string => `orders:draft:${owner}`;

export interface DraftFields {
    customer: string;
    external_number: string;
    due: string;
    note: string;
    lines: Line[];
    token: string;
    /** How many files were chosen: a file itself cannot be kept, only the fact. */
    files: number;
    /** «ЗВ-5»: the ticks of «Етапи зі сканером»; a draft kept before them has none. */
    route?: OrderRoute;
}

export interface StoredDraft extends DraftFields {
    saved_at: string;
}

const LineSchema = z.object({
    battery_id: z.number().int(),
    article: z.string(),
    display_name: z.string().nullable(),
    color: z.object({ bg: z.string(), fg: z.string() }).nullable(),
    media: z.unknown().nullable(),
    quantity: z.string(),
    made: z.number(),
});

const DraftSchema = z.object({
    customer: z.string(),
    external_number: z.string(),
    due: z.string(),
    note: z.string(),
    lines: z.array(LineSchema),
    token: z.string().min(1),
    files: z.number().int().nonnegative(),
    route: OrderRouteSchema.optional(),
    saved_at: z.string(),
});

/** Whose draft this browser keeps: the signed-in card, from the session the panel already holds. */
export function useDraftOwner(): string | null {
    const queryClient = useQueryClient();
    const [owner] = useState(() => {
        const session = queryClient.getQueryData<SessionCheck>(foremanKeys.session());
        const id = session?.worker_pk ?? session?.worker_id;
        return id === undefined || id === null || id === '' ? null : String(id);
    });
    return owner;
}

/** The stored draft, or null — none, unreadable, older than 14 days, or a store that refuses. */
export function readDraft(owner: string | null, now: number = Date.now()): StoredDraft | null {
    if (owner === null) return null;
    try {
        const raw = window.localStorage.getItem(draftKey(owner));
        if (raw === null) return null;
        const parsed = DraftSchema.safeParse(JSON.parse(raw));
        const savedAt = parsed.success ? Date.parse(parsed.data.saved_at) : Number.NaN;
        if (!parsed.success || Number.isNaN(savedAt) || now - savedAt > DRAFT_MAX_AGE_MS) {
            window.localStorage.removeItem(draftKey(owner));
            return null;
        }
        return parsed.data as StoredDraft;
    } catch {
        return null;
    }
}

export function clearDraft(owner: string | null): void {
    if (owner === null) return;
    try {
        window.localStorage.removeItem(draftKey(owner));
    } catch {
        // A store that refuses holds nothing to clear.
    }
}

/** Whether the form holds anything a person typed (the prefilled customer alone is not a draft). */
export function hasContent(fields: DraftFields, defaultCustomer: string): boolean {
    return (
        fields.lines.length > 0 ||
        fields.external_number.trim() !== '' ||
        fields.due !== '' ||
        fields.note.trim() !== '' ||
        fields.files > 0 ||
        fields.customer !== defaultCustomer ||
        (fields.route !== undefined &&
            (Object.keys(FULL_LINE) as (keyof OrderRoute)[]).some(
                (kind) => fields.route?.[kind] !== FULL_LINE[kind],
            ))
    );
}

const DAY = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    day: '2-digit',
    month: '2-digit',
});
const TIME = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    hour: '2-digit',
    minute: '2-digit',
});

/** «25.11 14:05» — when the draft was last written, in the plant's time. */
export function draftWhen(savedAt: string): string {
    const at = new Date(savedAt);
    return Number.isNaN(at.getTime()) ? savedAt : `${DAY.format(at)} ${TIME.format(at)}`;
}

/**
 * Writes the form on every change while `owner` is known. Returns whether the
 * last write held (`null` before any) and `stop()`, which ends the writing
 * once the order is placed — the page is leaving and the draft is spent.
 */
export function useOrderDraft(
    owner: string | null,
    fields: DraftFields,
    defaultCustomer: string,
): { stored: boolean | null; stop: () => void } {
    const [stored, setStored] = useState<boolean | null>(null);
    const stopped = useRef(false);
    const snapshot = JSON.stringify(fields);
    const content = hasContent(fields, defaultCustomer);

    useEffect(() => {
        if (owner === null || stopped.current) return;
        try {
            if (content) {
                const draft = { ...(JSON.parse(snapshot) as DraftFields), saved_at: '' };
                draft.saved_at = new Date().toISOString();
                window.localStorage.setItem(draftKey(owner), JSON.stringify(draft));
            } else {
                window.localStorage.removeItem(draftKey(owner));
            }
        } catch {
            // The store refused (blocked site data, a full quota): an event from
            // outside React, said on the next tick, never a silent loss.
            queueMicrotask(() => setStored(false));
        }
    }, [owner, snapshot, content]);

    return {
        stored,
        stop: () => {
            stopped.current = true;
        },
    };
}
