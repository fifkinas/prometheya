import { useCallback, useEffect, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import type { BoundWorker, StationView } from '@/api/production.api';
import { authKeys, productionKeys } from '@/api/queryKeys';
import { STATION_LOGIN_IDLE_MS } from '@/features/workplace/StationLoginModal';

import { classifyScan } from './scans';
import { playScanSound } from './scanSound';
import { stationErrorText } from './stationErrors';
import { useWedgeScanner } from './useWedgeScanner';

/**
 * How long the server's sentence about a badge stays on the wall. It is about
 * the moment of the scan; left there, it would read as the table's state an
 * hour later.
 */
export const BADGE_NOTICE_MS = 10_000;

export interface BadgeSeat {
    /** The server's refusal of the last badge, word for word, or null. */
    notice: string | null;
    /** Who holds the table, once a badge asked to take it. Set = the occupied step. */
    occupant: BoundWorker | null;
    /** Somebody else sat down between the occupied answer and «Пересісти сюди». */
    occupantChanged: boolean;
    pending: boolean;
    /** «Пересісти сюди»: the held badge again, displacing the named person only. */
    displace: () => void;
    /** «Скасувати»: the held badge is forgotten. */
    cancel: () => void;
}

interface BadgeSeatOptions {
    /** The station's workplace code: the table a badge takes. */
    code: string;
    /** Called with the seated person's id, so the header opens their cabinet. */
    onSeated: (workerId: number) => void;
}

/**
 * A badge scanned at the station («Т-1»): the «З-5b» seat with the person's
 * session, minus the typing.
 *
 * The scanner is the same document-level wedge every station reads; this hook
 * acts only on a burst `classifyScan` calls a badge, and the work screen below
 * drops the same burst (`isStationGesture`), so a badge is never a malformed
 * serial. The answer is `/auth/station-badge`'s, which is the bind route's own:
 * a free table is taken and the cabinet opens on it; an occupied one names the
 * person first and «Пересісти сюди» sends the same badge with that person's id;
 * the same badge at a table it already holds simply opens the cabinet again.
 *
 * The badge's digits live in a ref, never in state or on screen, and are
 * forgotten after a minute on the occupied step — the PIN modal's rule for a
 * shared screen. Every refusal is the server's one sentence; the wall adds no
 * hint the server withheld.
 */
export function useBadgeSeat({ code, onSeated }: BadgeSeatOptions): BadgeSeat {
    const queryClient = useQueryClient();
    const [notice, setNotice] = useState<{ text: string; id: number } | null>(null);
    const [occupant, setOccupant] = useState<BoundWorker | null>(null);
    const [occupantChanged, setOccupantChanged] = useState(false);
    const heldBadge = useRef<string | null>(null);
    const noticeId = useRef(0);

    const onSeatedRef = useRef(onSeated);
    useEffect(() => {
        onSeatedRef.current = onSeated;
    }, [onSeated]);

    const forget = useCallback(() => {
        heldBadge.current = null;
        setOccupant(null);
        setOccupantChanged(false);
    }, []);

    const seat = useMutation({
        /** `displaceFor` null: take a free table. A worker id: displace that person only. */
        mutationFn: ({ badge, displaceFor }: { badge: string; displaceFor: number | null }) =>
            authApi.stationBadge({
                code: badge,
                workplace_code: code,
                ...(displaceFor === null
                    ? {}
                    : { displace: true, expected_occupant_id: displaceFor }),
            }),
        onMutate: () => setNotice(null),
        onSuccess: (result, { displaceFor }) => {
            // The occupied answer is a question on the screen, not a verdict,
            // so it plays nothing; the tone comes with the seat or the refusal.
            if (result.result === 'occupied' && result.occupant) {
                setOccupantChanged(
                    displaceFor !== null && result.occupant.worker_id !== displaceFor,
                );
                setOccupant(result.occupant);
                return;
            }
            queryClient.setQueryData<StationView>(productionKeys.station(code), (prev) =>
                prev ? { ...prev, binding: result.binding } : prev,
            );
            void queryClient.invalidateQueries({ queryKey: productionKeys.station(code) });
            // The session this badge opened is what turns the cabinet's read
            // half into the table's controls, so the panel reads it now.
            void queryClient.invalidateQueries({ queryKey: authKeys.myTable() });
            forget();
            playScanSound('accepted');
            if (result.binding) onSeatedRef.current(result.binding.worker_id);
        },
        onError: (refusal) => {
            playScanSound('refused');
            forget();
            noticeId.current += 1;
            setNotice({ text: stationErrorText(refusal), id: noticeId.current });
        },
    });

    const { mutate, isPending } = seat;

    const onScan = useCallback(
        (text: string) => {
            const scanned = classifyScan(text);
            if (scanned.kind !== 'badge' || isPending) return;
            // A second badge on the occupied step is a new question about the
            // table, not an answer to the first one.
            heldBadge.current = scanned.code;
            setOccupant(null);
            setOccupantChanged(false);
            mutate({ badge: scanned.code, displaceFor: null });
        },
        [isPending, mutate],
    );

    useWedgeScanner({ enabled: true, onScan });

    // The occupied step forgets the badge after a minute without an answer.
    useEffect(() => {
        if (!occupant || isPending) return;
        const timer = window.setTimeout(forget, STATION_LOGIN_IDLE_MS);
        return () => window.clearTimeout(timer);
    }, [occupant, isPending, forget]);

    useEffect(() => {
        if (!notice) return;
        const timer = window.setTimeout(() => {
            setNotice((prev) => (prev?.id === notice.id ? null : prev));
        }, BADGE_NOTICE_MS);
        return () => window.clearTimeout(timer);
    }, [notice]);

    const displace = useCallback(() => {
        const badge = heldBadge.current;
        if (badge === null || occupant === null) return;
        mutate({ badge, displaceFor: occupant.worker_id });
    }, [mutate, occupant]);

    return {
        notice: notice?.text ?? null,
        occupant,
        occupantChanged,
        pending: isPending,
        displace,
        cancel: forget,
    };
}
