import { z } from 'zod';

import { DraftPayloadSchema, type DraftPayload } from '@/api/orderDrafts.api';

import { draftKey, readDraft, type DraftFields } from './useOrderDraft';

/**
 * The browser's copies of the drafts («ЗВ-8»): what the person typed and the
 * server has not said yes to yet.
 *
 * The server is where a draft lives. A copy is written here on every change,
 * under the owner and the form's token, and removed the moment the server has
 * taken that same text, so a copy that is here is always ahead of the server.
 *
 * `waiting` has had no answer: no network, or the page closed before the save
 * went out; it is sent again by itself. `refused` was answered: the server
 * said no, and nothing sends it again but the person (invariant 29).
 *
 * Every access sits in try/catch: a private window, a full store or a refused
 * one leaves the form saving to the server, only without this second place.
 */

export type LocalState = 'waiting' | 'refused';

export interface LocalDraft {
    payload: DraftPayload;
    state: LocalState;
    /** The server's sentence, of a refused one. */
    reason: string | null;
}

const LocalDraftSchema = z.object({
    payload: DraftPayloadSchema,
    state: z.enum(['waiting', 'refused']),
    reason: z.string().nullable(),
});

const prefix = (owner: string): string => `${draftKey(owner)}:`;
export const localDraftKey = (owner: string, token: string): string => `${prefix(owner)}${token}`;

/** What travels and what is kept: the form's own fields and nothing a line carries beside them. */
export function toPayload(fields: DraftFields, savedAt: string): DraftPayload {
    return {
        customer: fields.customer,
        external_number: fields.external_number,
        due: fields.due,
        note: fields.note,
        lines: fields.lines.map((line) => ({
            battery_id: line.battery_id,
            article: line.article,
            display_name: line.display_name,
            color: line.color ? { bg: line.color.bg, fg: line.color.fg } : null,
            media: line.media
                ? {
                      photo: line.media.photo,
                      model3d: line.media.model3d,
                      model3d_thumb: line.media.model3d_thumb,
                  }
                : null,
            quantity: line.quantity,
            made: line.made,
        })),
        token: fields.token,
        files: fields.files,
        ...(fields.route ? { route: fields.route } : {}),
        saved_at: savedAt,
    };
}

/** Back into the form's fields; `null` ticks are no ticks, and the moment is not a field. */
export function toFields(payload: DraftPayload): DraftFields {
    return {
        customer: payload.customer,
        external_number: payload.external_number,
        due: payload.due,
        note: payload.note,
        lines: payload.lines,
        token: payload.token,
        files: payload.files,
        ...(payload.route ? { route: payload.route } : {}),
    };
}

/** Whether the copy was written. */
export function writeLocal(owner: string | null, draft: LocalDraft): boolean {
    if (owner === null) return false;
    try {
        window.localStorage.setItem(
            localDraftKey(owner, draft.payload.token),
            JSON.stringify(draft),
        );
        return true;
    } catch {
        return false;
    }
}

export function readLocal(owner: string | null, token: string): LocalDraft | null {
    if (owner === null) return null;
    try {
        const raw = window.localStorage.getItem(localDraftKey(owner, token));
        if (raw === null) return null;
        const parsed = LocalDraftSchema.safeParse(JSON.parse(raw));
        return parsed.success && parsed.data.payload.token === token ? parsed.data : null;
    } catch {
        return null;
    }
}

export function removeLocal(owner: string | null, token: string): void {
    if (owner === null) return;
    try {
        window.localStorage.removeItem(localDraftKey(owner, token));
    } catch {
        // A store that refuses holds nothing to remove.
    }
}

/**
 * Takes the copy away only if it is still the one the server has just taken:
 * another tab may have typed into the same draft meanwhile.
 */
export function removeLocalIfSame(owner: string | null, sent: DraftPayload): void {
    const held = readLocal(owner, sent.token);
    if (held?.payload.saved_at === sent.saved_at) removeLocal(owner, sent.token);
}

/**
 * Marks the copy as answered «no», unless it has been typed over since.
 * Whether the browser still holds the draft, in whichever text.
 */
export function refuseLocal(owner: string | null, sent: DraftPayload, reason: string): boolean {
    const held = readLocal(owner, sent.token);
    if (held === null) return false;
    if (held.payload.saved_at !== sent.saved_at) return true;
    return writeLocal(owner, { payload: sent, state: 'refused', reason });
}

/** Every copy this owner has in this browser, the newest first. */
export function listLocal(owner: string | null): LocalDraft[] {
    if (owner === null) return [];
    const tokens: string[] = [];
    try {
        const start = prefix(owner);
        for (let i = 0; i < window.localStorage.length; i += 1) {
            const key = window.localStorage.key(i);
            if (key?.startsWith(start)) tokens.push(key.slice(start.length));
        }
    } catch {
        return [];
    }
    return tokens
        .map((token) => readLocal(owner, token))
        .filter((draft): draft is LocalDraft => draft !== null)
        .sort((a, b) => (b.payload.saved_at ?? '').localeCompare(a.payload.saved_at ?? ''));
}

/**
 * The single copy every browser kept before «ЗВ-8» becomes a draft of its own,
 * once: it waits here under its own token, and the next sending takes it to
 * the server. The old key goes only after the new copy is written, so a store
 * that refuses loses nothing.
 */
export function carryOverOldDraft(owner: string | null): string | null {
    const old = readDraft(owner);
    if (owner === null || old === null) return null;
    const { saved_at: savedAt, ...fields } = old;
    const written =
        readLocal(owner, fields.token) !== null ||
        writeLocal(owner, {
            payload: toPayload(fields, savedAt),
            state: 'waiting',
            reason: null,
        });
    if (!written) return null;
    try {
        window.localStorage.removeItem(draftKey(owner));
    } catch {
        // Left for the next time; the copy under the token is then found and kept.
    }
    return fields.token;
}

/**
 * What the form opens on: this browser's copy while the server has not taken
 * it, unless the draft was changed on another computer since.
 */
export function newerDraft(
    stored: DraftPayload | null,
    local: LocalDraft | null,
): { payload: DraftPayload; from: 'server' | 'browser' } | null {
    if (local === null) return stored && { payload: stored, from: 'server' };
    if (stored === null) return { payload: local.payload, from: 'browser' };
    const storedAt = Date.parse(stored.saved_at ?? '');
    const localAt = Date.parse(local.payload.saved_at ?? '');
    return storedAt > localAt
        ? { payload: stored, from: 'server' }
        : { payload: local.payload, from: 'browser' };
}
