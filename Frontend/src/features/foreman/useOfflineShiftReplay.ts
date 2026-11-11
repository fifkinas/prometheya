import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import * as Sentry from '@sentry/react';

import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { authKeys, foremanKeys } from '@/api/queryKeys';
import { viewAsApi } from '@/api/viewAs.api';
import { useToast } from '@/components/ui';
import { formatStartDate } from '@/lib/date';
import { log } from '@/lib/log';
import type { SyncShiftPayload } from '@/types';

import { onQueueChange, readQueue, removeSent } from './offlineShiftQueue';

/** The timer's period; the `online` event and the mount trigger as well. */
export const REPLAY_EVERY_MS = 30_000;

/**
 * One queued report as the book's notice draws it.
 *
 * `waiting` — not tried on this page load yet, or tried and the server was
 * not there: no answer at all, a 5xx, or a 401 (the session lapsed; the
 * report waits for the next sign-in rather than being called refused).
 * `refused` — the server answered with anything else, and `message` is its
 * sentence. Held in memory only: a reload tries every own report again.
 */
export interface OfflineReportRow {
    /** Unique within the list: the position and the report's JSON. */
    key: string;
    payload: SyncShiftPayload;
    /** `other` is a report another foreman queued on this device. */
    owner: 'own' | 'other';
    state: 'waiting' | 'refused';
    message: string | null;
}

/**
 * Is this report the signed-in foreman's own?
 *
 * The server takes the foreman from the cookie and ignores
 * `payload.foreman_code`, so a report queued by one foreman and replayed under
 * another's session on a shared tablet would be written into the other's
 * shift. Only a report that names this session's code, both non-empty, is
 * ever sent.
 */
export const isOwnReport = (payload: SyncShiftPayload, foremanCode: string): boolean =>
    Boolean(foremanCode) && Boolean(payload.foreman_code) && payload.foreman_code === foremanCode;

const reportKey = (payload: SyncShiftPayload) => JSON.stringify(payload);

/**
 * Sends the foreman's offline reports from the book itself («СК-43»).
 *
 * The replay used to live on the wall kiosk page, which holds nobody's
 * session and which nobody opens, so a report queued on any device a foreman
 * actually uses was never sent. Mounted by `ForemanDashboard`, so every host
 * of the book carries it. Triggers: the mount, every `REPLAY_EVERY_MS`, the
 * browser's `online` event, and «Надіслати ще раз»; one run at a time.
 *
 * `enabled` is the book's own `submit_reports` gate. The view-as mode is
 * checked here as well: there the permissions are the other person's, and the
 * server refuses every write, so a replay would only turn a waiting report
 * into a refused one under somebody else's eyes.
 */
export function useOfflineShiftReplay({
    foremanCode,
    enabled,
}: {
    foremanCode: string;
    enabled: boolean;
}) {
    const queryClient = useQueryClient();
    const toast = useToast();

    // The same question `ViewAsBanner` asks. A failed check is asked again on
    // the replay's own period: the book is often opened with no network, and
    // the replay must start once the check can be answered.
    const { data: viewingAs } = useQuery({
        queryKey: authKeys.viewingAs(),
        queryFn: () => viewAsApi.current(),
        retry: false,
        refetchInterval: (query) => (query.state.status === 'error' ? REPLAY_EVERY_MS : false),
    });
    const mayReplay = enabled && Boolean(foremanCode) && viewingAs === null;

    const [queue, setQueue] = useState<SyncShiftPayload[]>([]);
    // Refused reports by JSON, with the server's sentence. The ref is what the
    // run reads between awaits; the state is the same map for the render.
    const refused = useRef<ReadonlyMap<string, string>>(new Map());
    const [refusedView, setRefusedView] = useState<ReadonlyMap<string, string>>(() => new Map());
    const changeRefused = useCallback((change: (next: Map<string, string>) => void) => {
        const next = new Map(refused.current);
        change(next);
        refused.current = next;
        setRefusedView(next);
    }, []);
    // One Sentry event per report per page load, at its first refusal.
    const reported = useRef(new Set<string>());
    const alive = useRef(true);

    const refresh = useCallback(async () => {
        try {
            const current = await readQueue();
            if (alive.current) setQueue(current);
        } catch (error) {
            log.error('[offline-replay] IndexedDB read failed', error);
        }
    }, []);

    useEffect(() => {
        alive.current = true;
        readQueue().then(
            (current) => {
                if (alive.current) setQueue(current);
            },
            (error: unknown) => log.error('[offline-replay] IndexedDB read failed', error),
        );
        const unsubscribe = onQueueChange(() => void refresh());
        return () => {
            alive.current = false;
            unsubscribe();
        };
    }, [refresh]);

    const inFlight = useRef(false);
    const again = useRef(false);

    const pass = useCallback(async () => {
        const pending = await readQueue();
        for (const payload of pending) {
            if (!isOwnReport(payload, foremanCode)) continue;
            const key = reportKey(payload);
            if (refused.current.has(key)) continue;
            const day = formatStartDate(payload.shift_date);
            try {
                await foremanApi.syncShift(payload);
            } catch (error) {
                const answered =
                    error instanceof ApiError && error.status !== 401 && error.status < 500;
                if (!answered) {
                    log.warn('[offline-replay] report kept, server not reached:', String(error));
                    continue;
                }
                const sentence = error.message;
                changeRefused((next) => next.set(key, sentence));
                // The book drew this shift as closed when it was queued; the
                // server did not close it, so the book must hear the truth.
                void queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() });
                if (!reported.current.has(key)) {
                    reported.current.add(key);
                    Sentry.captureException(error, { extra: { shiftDate: payload.shift_date } });
                }
                continue;
            }
            await removeSent(payload);
            void queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() });
            toast.success(`Звіт за ${day} надіслано`);
        }
    }, [changeRefused, foremanCode, queryClient, toast]);

    const run = useCallback(async () => {
        if (!mayReplay) return;
        if (inFlight.current) return;
        inFlight.current = true;
        try {
            do {
                again.current = false;
                await pass();
            } while (again.current && alive.current);
        } catch (error) {
            log.error('[offline-replay] IndexedDB failure', error);
        } finally {
            inFlight.current = false;
            await refresh();
        }
    }, [mayReplay, pass, refresh]);

    useEffect(() => {
        if (!mayReplay) return;
        const trigger = () => void run();
        trigger();
        const intervalId = setInterval(trigger, REPLAY_EVERY_MS);
        window.addEventListener('online', trigger);
        return () => {
            clearInterval(intervalId);
            window.removeEventListener('online', trigger);
        };
    }, [mayReplay, run]);

    /** «Надіслати ще раз»: the report waits again and is tried now. */
    const retry = useCallback(
        (row: OfflineReportRow) => {
            changeRefused((next) => next.delete(reportKey(row.payload)));
            // A run already under way picks the report up before it ends.
            again.current = true;
            void run();
        },
        [changeRefused, run],
    );

    /** «Прибрати з пристрою», after the notice's confirm. */
    const remove = useCallback(
        async (row: OfflineReportRow) => {
            await removeSent(row.payload);
            changeRefused((next) => next.delete(reportKey(row.payload)));
        },
        [changeRefused],
    );

    const rows = useMemo<OfflineReportRow[]>(
        () =>
            queue.map((payload, index) => {
                const key = reportKey(payload);
                const message = refusedView.get(key) ?? null;
                return {
                    key: `${String(index)}:${key}`,
                    payload,
                    owner: isOwnReport(payload, foremanCode) ? 'own' : 'other',
                    state: message === null ? 'waiting' : 'refused',
                    message,
                };
            }),
        [queue, foremanCode, refusedView],
    );

    return { rows, retry, remove };
}
