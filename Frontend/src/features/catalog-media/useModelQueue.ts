import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query';

import { catalogApi, type CatalogOwnerKind, type PendingState } from '../../api/catalog.api';
import { catalogKeys } from '../../api/queryKeys';
import { UploadCancelledError, type UploadProgress } from '../../api/upload';
import { useToast } from '../../components/ui';
import { kyivClock, kyivDate, kyivDayClock } from '../control-panel/sections/production/kyivClock';

/** How often the panel asks while the worker has the job — the bar moves one pass at a time. */
const POLL_WHILE_WORKING_MS = 5_000;

/** «14:20» for today, «03.10 о 14:20» for a job that has waited since another day. */
export function sinceWords(iso: string | null): string {
    if (!iso) return '-';
    return kyivDate(iso) === kyivDate(new Date().toISOString())
        ? kyivClock(iso)
        : kyivDayClock(iso);
}

/** Whole minutes since a moment, in words: the worker reports steps, not seconds. */
export function minutesWords(iso: string | null): string {
    if (!iso) return '';
    const minutes = Math.floor((Date.now() - new Date(iso).getTime()) / 60_000);
    return minutes < 1 ? 'менше хвилини' : `${minutes} хв`;
}

export function errorMessage(error: unknown, fallback: string): string {
    return error instanceof Error && error.message ? error.message : fallback;
}

export interface ModelQueue {
    /** The card's job, the worker's pulse and the live model, while `enabled`. */
    state: UseQueryResult<PendingState>;
    /** The file being sent and how far it got, or null when nothing is in flight. */
    uploading: (UploadProgress & { name: string }) | null;
    /** Send a file over 6 MB through the big door; `onAccepted` runs once the queue has it. */
    start: (file: File, onAccepted?: () => void) => void;
    /** Stop the transfer. Nothing reached the queue, so nothing is said. */
    cancel: () => void;
}

/**
 * The big door's state for one card: the pending read and the upload in flight.
 *
 * The read runs only for somebody who may write (the routes answer 403 to
 * anybody else), polls every five seconds while the worker has the job, and
 * otherwise only on focus — a job that is ready or failed changes when a
 * person acts, not on its own.
 */
export function useModelQueue(
    ownerKind: CatalogOwnerKind,
    ownerId: number,
    enabled: boolean,
): ModelQueue {
    const toast = useToast();
    const queryClient = useQueryClient();
    const key = catalogKeys.pending(ownerKind, ownerId);
    const abort = useRef<AbortController | null>(null);
    const [uploading, setUploading] = useState<ModelQueue['uploading']>(null);

    const state = useQuery<PendingState>({
        queryKey: key,
        queryFn: () => catalogApi.getPending(ownerKind, ownerId),
        enabled,
        refetchOnWindowFocus: true,
        refetchInterval: (query) => {
            const status = query.state.data?.job?.status;
            return status === 'queued' || status === 'processing' ? POLL_WHILE_WORKING_MS : false;
        },
    });

    // A transfer must not outlive the panel that shows its bar.
    useEffect(() => () => abort.current?.abort(), []);

    const start = (file: File, onAccepted?: () => void) => {
        const controller = new AbortController();
        abort.current = controller;
        setUploading({ name: file.name, sent: 0, total: file.size });
        catalogApi
            .uploadPending(ownerKind, ownerId, file, {
                signal: controller.signal,
                onProgress: (progress) => setUploading({ name: file.name, ...progress }),
            })
            .then(
                (answer) => {
                    // The queued job is the durable change on screen — no toast.
                    queryClient.setQueryData(key, answer);
                    void queryClient.invalidateQueries({ queryKey: key });
                    onAccepted?.();
                },
                (error: unknown) => {
                    if (error instanceof UploadCancelledError) return;
                    toast.error(errorMessage(error, 'Не вдалося надіслати модель'), 6000);
                },
            )
            .finally(() => {
                if (abort.current === controller) abort.current = null;
                setUploading(null);
            });
    };

    const cancel = () => abort.current?.abort();

    return { state, uploading, start, cancel };
}
