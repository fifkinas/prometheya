import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError } from '@/api/client';
import { productionApi } from '@/api/production.api';
import type { BindResult, BoundWorker, PhoneWorkplace } from '@/api/production.api';
import { authKeys, productionKeys } from '@/api/queryKeys';

/**
 * Taking a table from a phone, whichever door the code came through
 * («З-5», shared since «П-10», 26.09.2026).
 *
 * The sticker page (`/w/:code`) and the cabinet's «Стіл» tab — the camera, the
 * code field, the hall plan — all end here, so the one rule that protects
 * somebody else's credit lives in one place: **the name in the dialog is never
 * older than the tap.** `displace` releases whoever holds the table when it
 * arrives, not whoever the phone showed, so the table is read again before the
 * dialog opens and again before the displacing `/bind` goes out; if the person
 * changed in between, nothing is sent and the dialog shows the new name
 * (review of «З-5», 11.09.2026). The sitting shown goes with the request
 * (`seat_id`, «Ж-15c»), and the server refuses to release anybody else.
 *
 * Every read goes through the query cache under the table's own key, so a
 * screen that already reads the table (the sticker page's card) sees the
 * re-read and its error as its own.
 */

/** The poll that stands in for the socket on a phone. */
export const REFRESH_MS = 30_000;

export function statusOf(error: unknown): number | null {
    return error instanceof ApiError ? error.status : null;
}

/** A 4xx is the server's answer and asking again changes nothing; the network is worth two more tries. */
export function retryTransient(failures: number, error: unknown): boolean {
    const status = statusOf(error);
    if (status !== null && status < 500) return false;
    return failures < 2;
}

/**
 * The server's own sentence when it sent one, else the contract's sentence for
 * the same refusal. `ApiError` falls back to «API Error: 404» when a proxy
 * answered instead of the backend, and that is not something to show a worker.
 */
export function refusalText(error: unknown, fallback: string): string {
    if (error instanceof ApiError) {
        const detail = (error.data as { detail?: unknown } | null)?.detail;
        return typeof detail === 'string' && detail ? detail : fallback;
    }
    return error instanceof Error && error.message ? error.message : fallback;
}

export const phoneWorkplaceQuery = (code: string) => ({
    queryKey: productionKeys.phoneWorkplace(code),
    queryFn: () => productionApi.getWorkplaceForPhone(code),
    retry: retryTransient,
});

interface TakeTableOptions {
    /**
     * Whether this binding is the caller's own. A plain boolean and not a type
     * guard: a guard's false branch would narrow «somebody else holds it» down
     * to «nobody holds it».
     */
    isMine: (person: BoundWorker) => boolean;
    /** A `/bind` that did not come back `occupied`: the table is this person's now. */
    onBound?: (result: BindResult) => void;
}

interface Asked {
    code: string;
    /** The sitting the dialog was opened for; a poll that brings back another says so. */
    seenSeat: number;
}

export function useTakeTable({ isMine, onBound }: TakeTableOptions) {
    const queryClient = useQueryClient();
    /** Set = the dialog is wanted; the person it shows is always the current read. */
    const [asked, setAsked] = useState<Asked | null>(null);
    /** A re-read of the table before the dialog opens or before `displace` goes out. */
    const [checking, setChecking] = useState(false);
    /** The re-read that failed — a table that does not exist, the phone off the plant network. */
    const [readError, setReadError] = useState<unknown>(null);

    // The dialog's table, kept fresh while it is open. The same key as the
    // sticker page's own read, so the two are one cache entry there. Never
    // read on mount: the dialog opens on an answer just received — the re-read
    // or `/bind`'s own `occupied` — and a second read at that instant could only
    // replace the name the person is about to see with an older one. The
    // displacing tap reads again anyway.
    const dialogQuery = useQuery({
        ...phoneWorkplaceQuery(asked?.code ?? ''),
        enabled: asked !== null,
        // Fresh for a poll's length: switching the observer onto this table is
        // a change of key, and a key change reads again whatever is stale.
        staleTime: REFRESH_MS,
        refetchOnMount: false,
        refetchOnWindowFocus: false,
        refetchInterval: REFRESH_MS,
    });

    const bindMutation = useMutation({
        /** `false`: take a free table. A sitting's id: displace that person, and only them. */
        mutationFn: ({ code, displace }: { code: string; displace: false | number }) =>
            displace === false
                ? productionApi.bind(code, undefined)
                : productionApi.bind(code, true, displace),
        onSuccess: (result, { code }) => {
            const queryKey = productionKeys.phoneWorkplace(code);
            if (result.result === 'occupied') {
                // Somebody sat down between the read and the tap. That is an
                // answer, not a refusal: show who, and let the person choose.
                queryClient.setQueryData<PhoneWorkplace>(queryKey, (prev) =>
                    prev
                        ? { ...prev, workplace: result.workplace, occupant: result.occupant }
                        : prev,
                );
                setAsked(result.occupant ? { code, seenSeat: result.occupant.seat_id } : null);
                return;
            }
            setAsked(null);
            if (result.binding) {
                queryClient.setQueryData<PhoneWorkplace>(queryKey, (prev) => ({
                    workplace: result.workplace,
                    occupant: result.binding,
                    own_binding: null,
                    plan: prev?.plan ?? null,
                }));
            }
            onBound?.(result);
            void queryClient.invalidateQueries({ queryKey });
            void queryClient.invalidateQueries({ queryKey: authKeys.myTable() });
            void queryClient.invalidateQueries({ queryKey: authKeys.myTables() });
        },
    });

    /**
     * Who holds the table right now, straight from the server. `null` when the
     * read failed: the reason is then `readError` and the query's own error,
     * and nothing is decided on a stale answer. GET /workplace has no rate
     * bucket, so this costs nothing from `/bind`'s.
     */
    const readNow = async (code: string): Promise<PhoneWorkplace | null> => {
        setChecking(true);
        setReadError(null);
        try {
            return await queryClient.fetchQuery({ ...phoneWorkplaceQuery(code), staleTime: 0 });
        } catch (error) {
            setReadError(error);
            return null;
        } finally {
            setChecking(false);
        }
    };

    /**
     * Take this table. `lastRead` is what the screen already shows: free as last
     * read goes straight to `/bind`, which without `displace` cannot push
     * anybody off, and a table taken meanwhile comes back `occupied`. Anything
     * else is read again first, because that read may be half a minute old or
     * older after the tab slept.
     */
    const take = async (code: string, lastRead?: PhoneWorkplace) => {
        bindMutation.reset();
        setAsked(null);
        setReadError(null);
        if (lastRead?.occupant === null) {
            bindMutation.mutate({ code, displace: false });
            return;
        }
        const now = await readNow(code);
        if (!now) return;
        if (now.occupant === null) bindMutation.mutate({ code, displace: false });
        // «И-6d»: a table today's plan reserves offers no «Пересісти сюди» of
        // its own. `/bind` decides: the refusal, with the occupant's name and
        // who can move him, or — for the person the plan names, at a table an
        // unnamed one holds («И-6» review) — `occupied`, which opens the dialog.
        else if (!isMine(now.occupant) && now.plan?.reserved)
            bindMutation.mutate({ code, displace: false });
        else if (!isMine(now.occupant)) setAsked({ code, seenSeat: now.occupant.seat_id });
        // Already one's own: the screens that show it refetch and say so.
        else void queryClient.invalidateQueries({ queryKey: authKeys.myTable() });
    };

    // The dialog shows the current occupant, never a copy taken when it opened.
    const current = asked ? dialogQuery.data : undefined;
    const dialogPerson =
        asked && current?.occupant && !isMine(current.occupant) ? current.occupant : null;
    // Once the table is free or turns out to be one's own, the wish to see the
    // dialog is dropped too, so a later poll cannot pop it open by itself.
    if (asked !== null && current !== undefined && dialogPerson === null) setAsked(null);

    /** «Пересісти сюди»: the last look before somebody loses the table. */
    const displaceShown = async () => {
        if (!asked || !dialogPerson) return;
        const { code } = asked;
        const shown = dialogPerson;
        bindMutation.reset();
        const now = await readNow(code);
        if (!now) return;
        if (now.occupant === null) {
            setAsked(null);
            bindMutation.mutate({ code, displace: false });
            return;
        }
        // Somebody else by now: send nothing; the dialog re-renders with the new name.
        if (isMine(now.occupant) || now.occupant.seat_id !== shown.seat_id) return;
        bindMutation.mutate({ code, displace: shown.seat_id });
    };

    const cancel = () => {
        bindMutation.reset();
        setAsked(null);
    };

    return {
        take,
        displaceShown,
        cancel,
        /** The table the dialog is about, with its label once read. */
        dialogWorkplace: asked ? (current?.workplace ?? null) : null,
        dialogPerson,
        occupantChanged: dialogPerson !== null && dialogPerson.seat_id !== asked?.seenSeat,
        /** A `/bind` or its re-read in flight. */
        pending: bindMutation.isPending || checking,
        bindError: bindMutation.error,
        readError,
    };
}
