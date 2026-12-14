import { useEffect, useState, useSyncExternalStore } from 'react';
import { useQueryClient } from '@tanstack/react-query';

import { orderDraftsApi } from '@/api/orderDrafts.api';
import { orderKeys } from '@/api/queryKeys';
import { log } from '@/lib/log';

import { DraftSaver, RETRY_MS, sendWaiting, type DraftStatus } from './draftEngine';
import { carryOverOldDraft, listLocal } from './draftStore';
import { isWorthKeeping } from './draftWords';
import type { DraftFields } from './useOrderDraft';

/**
 * Joins the form to its `DraftSaver` («ЗВ-8»).
 *
 * One mounted form is one token: a form that takes another one is mounted
 * anew, `key={token}`. That is «Продовжити» pressed on another draft.
 *
 * The placement reads: `await draft.settle()`, then `POST /orders`, then
 * `draft.placed()` or `draft.resume()`. Both answers belong in the mutation's
 * own options, not in `mutate()`'s: those still run when the person has left
 * the form before the server answered.
 */
export function useDraftAutosave({
    owner,
    fields,
    defaultCustomer,
    stored,
    opened,
    enabled = true,
}: {
    owner: string | null;
    fields: DraftFields;
    defaultCustomer: string;
    /** The fields the form opened with, when the server has exactly these. */
    stored?: { fields: DraftFields; at: string };
    /** The form was opened on a draft, from the server or from this browser. */
    opened?: boolean;
    /** False on «Виправити»: a stale copy laid over a changed order is the danger there. */
    enabled?: boolean;
}): {
    status: DraftStatus;
    settle: () => Promise<void>;
    placed: () => void;
    resume: () => void;
    discard: () => Promise<void>;
    saveNow: () => void;
} {
    const queryClient = useQueryClient();
    const [saver] = useState(
        () =>
            new DraftSaver({
                owner,
                token: fields.token,
                save: orderDraftsApi.save,
                remove: orderDraftsApi.remove,
                stored,
                opened,
                onSaved: (first) => {
                    void queryClient.invalidateQueries({ queryKey: orderKeys.drafts() });
                    if (first) void queryClient.invalidateQueries({ queryKey: orderKeys.counts() });
                },
            }),
    );
    const status = useSyncExternalStore(saver.subscribe, saver.getStatus);

    const snapshot = JSON.stringify(fields);
    const worth = enabled && isWorthKeeping(fields, defaultCustomer);
    useEffect(() => {
        saver.change(JSON.parse(snapshot) as DraftFields, worth);
    }, [saver, snapshot, worth]);

    useEffect(() => {
        const hidden = () => {
            if (document.visibilityState === 'hidden') saver.flush();
        };
        const now = () => saver.flush();
        saver.enter();
        document.addEventListener('visibilitychange', hidden);
        window.addEventListener('pagehide', now);
        window.addEventListener('online', now);
        return () => {
            document.removeEventListener('visibilitychange', hidden);
            window.removeEventListener('pagehide', now);
            window.removeEventListener('online', now);
            saver.leave();
        };
    }, [saver]);

    return {
        status,
        settle: () => saver.settle(),
        placed: () => saver.placed(),
        resume: () => saver.resume(),
        discard: () => saver.discard(),
        saveNow: () => saver.saveNow(),
    };
}

/**
 * Takes the copies of this browser to the server while «Замовлення» is open:
 * the single draft of before «ЗВ-8» once, then whatever a closed form or a
 * reloaded page left waiting. Tried on opening, when the browser says the
 * network is back, and every `RETRY_MS` while something still waits, because
 * a server that was restarting sends no such word.
 */
export function useWaitingDrafts(owner: string | null): void {
    const queryClient = useQueryClient();
    useEffect(() => {
        let gone = false;
        let running = false;
        let timer: ReturnType<typeof setTimeout> | undefined;
        const run = async () => {
            if (running || gone) return;
            running = true;
            clearTimeout(timer);
            try {
                const { sent, waiting } = await sendWaiting(owner, orderDraftsApi.save);
                if (sent > 0) {
                    void queryClient.invalidateQueries({ queryKey: orderKeys.drafts() });
                    void queryClient.invalidateQueries({ queryKey: orderKeys.counts() });
                }
                if (waiting > 0 && !gone) timer = setTimeout(start, RETRY_MS);
            } finally {
                running = false;
            }
        };
        const start = () => {
            run().catch((error: unknown) => log.warn('[drafts] sending the copies failed', error));
        };
        carryOverOldDraft(owner);
        if (listLocal(owner).length > 0) start();
        window.addEventListener('online', start);
        return () => {
            gone = true;
            clearTimeout(timer);
            window.removeEventListener('online', start);
        };
    }, [owner, queryClient]);
}
