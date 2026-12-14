import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { z } from 'zod';

import type { SessionCheck } from '@/api/foreman.api';
import { OrderRouteSchema, type OrderRoute } from '@/api/orders.api';
import { foremanKeys } from '@/api/queryKeys';

import type { Line } from './entry';

/**
 * The NEW-order form's fields, and the one copy of them a browser kept before
 * «ЗВ-8» («У-9a» wave 2, P-167 D7), under `orders:draft:{worker_pk}`.
 *
 * Nothing writes that copy any more: `draftStore.ts` reads it once, makes it a
 * draft of its own and takes it to the server. A copy older than 14 days is
 * dropped on read.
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
