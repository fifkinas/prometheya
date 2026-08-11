import { useEffect } from 'react';
import * as Sentry from '@sentry/react';
import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { log } from '@/lib/log';
import type { SyncShiftPayload } from '../types';
import { get, set } from 'idb-keyval';

/**
 * Replays shift reports queued in IndexedDB while the tablet was offline.
 * Runs on mount, every 30 s, and whenever the browser comes back online.
 */
export function useOfflineShiftSync() {
    useEffect(() => {
        // Mount, the 30 s interval and the `online` listener can all fire while
        // a sync is still running; two concurrent runs would double-submit the
        // same report and last-write-wins the queue rewrite. One in-flight
        // guard covers all three triggers.
        let syncing = false;

        const syncPendingShifts = async () => {
            if (syncing) return;
            syncing = true;
            try {
                const queue: SyncShiftPayload[] = (await get('pending_shifts')) || [];
                if (!Array.isArray(queue) || queue.length === 0) return;

                log.info(`[offline-sync] found ${queue.length} stored report(s), sending...`);
                const remainingQueue = [];

                for (const payload of queue) {
                    try {
                        await foremanApi.syncShift(payload);
                        log.info('[offline-sync] report delivered');
                    } catch (error) {
                        // Anything that fails goes back in the queue, including
                        // a 403 or a 409 that will fail again on every retry.
                        // A jammed queue is bad; silently discarding a whole
                        // shift of attendance and output — which is what feeds
                        // payroll — is worse. So the report is kept and the
                        // reason is reported instead of swallowed, which is
                        // what the bare `catch` used to do.
                        remainingQueue.push(payload);

                        const reason =
                            error instanceof ApiError
                                ? `${error.status}: ${error.message}`
                                : String(error);
                        log.warn('[offline-sync] report refused, kept in the queue:', reason);

                        if (error instanceof ApiError && error.status !== 401) {
                            Sentry.captureException(error, {
                                extra: { queueLength: queue.length },
                            });
                        }
                    }
                }

                await set('pending_shifts', remainingQueue);
            } catch (error) {
                log.error('[offline-sync] IndexedDB failure', error);
            } finally {
                syncing = false;
            }
        };

        const runSync = () => {
            void syncPendingShifts();
        };
        const intervalId = setInterval(runSync, 30000);
        window.addEventListener('online', runSync);
        runSync();

        return () => {
            clearInterval(intervalId);
            window.removeEventListener('online', runSync);
        };
    }, []);
}
