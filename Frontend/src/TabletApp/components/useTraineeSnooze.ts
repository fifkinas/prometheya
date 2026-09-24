import { useEffect, useState } from 'react';

import type { TraineePromotion } from '@/api/foreman.api';

/**
 * «Пізніше, через годину» on the trial question («Р-17», owner 20.09.2026).
 *
 * The owner withdrew the undismissable dialog of 03.09.2026 the same day he
 * narrowed it to «Груп лідер» and «Керівник зміни»: the two people it is put
 * to may close it, and it comes back an hour later. Closing hides every
 * question on the list at that moment — hiding only the first would open the
 * second at once, the same lock with an extra tap — and a question that
 * arrives afterwards is shown the moment it arrives.
 *
 * `sessionStorage`, so a reload inside the hour keeps the dialog closed, and
 * the next browser session on a shared tablet asks again.
 */

const KEY = 'trainee_prompt_snooze';

export const SNOOZE_MS = 60 * 60 * 1000;

/** How often the dashboard looks whether an hour has passed. */
const CHECK_EVERY_MS = 60 * 1000;

/** Promotion id → the moment it may be asked again, in epoch milliseconds. */
export type Snoozed = Record<string, number>;

export function isSnoozed(snoozed: Snoozed, id: number, now: number): boolean {
    return (snoozed[String(id)] ?? 0) > now;
}

/** The map after closing these questions at `now`, with the expired entries dropped. */
export function withSnooze(snoozed: Snoozed, ids: number[], now: number): Snoozed {
    const next: Snoozed = {};
    for (const [id, until] of Object.entries(snoozed)) {
        if (until > now) next[id] = until;
    }
    for (const id of ids) next[String(id)] = now + SNOOZE_MS;
    return next;
}

function readSnoozed(): Snoozed {
    try {
        const raw = window.sessionStorage.getItem(KEY);
        const parsed: unknown = raw ? JSON.parse(raw) : {};
        return parsed !== null && typeof parsed === 'object' ? (parsed as Snoozed) : {};
    } catch {
        // Storage blocked, or somebody else's value under the key: nothing
        // closed, which asks the question — the safe direction.
        return {};
    }
}

function saveSnoozed(snoozed: Snoozed): void {
    try {
        window.sessionStorage.setItem(KEY, JSON.stringify(snoozed));
    } catch {
        // Storage blocked: the close still holds in memory until a reload.
    }
}

export function useTraineeSnooze(promotions: TraineePromotion[] | undefined): {
    waiting: TraineePromotion[];
    snoozeAll: () => void;
} {
    const [snoozed, setSnoozed] = useState<Snoozed>(readSnoozed);
    const [now, setNow] = useState(() => Date.now());

    useEffect(() => {
        const timer = setInterval(() => setNow(Date.now()), CHECK_EVERY_MS);
        return () => clearInterval(timer);
    }, []);

    const waiting = (promotions ?? []).filter((p) => !isSnoozed(snoozed, p.id, now));

    const snoozeAll = () => {
        const at = Date.now();
        const next = withSnooze(
            snoozed,
            waiting.map((p) => p.id),
            at,
        );
        saveSnoozed(next);
        setSnoozed(next);
        setNow(at);
    };

    return { waiting, snoozeAll };
}
