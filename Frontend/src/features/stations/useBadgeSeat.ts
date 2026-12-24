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

/** «КЯ-7»: how long the second badge scan that frees the table is waited for. */
export const RELEASE_WINDOW_MS = 15_000;

/**
 * «КЯ-7»: a second scan sooner than this after the `held` answer is the
 * same badge still in front of the scanner, not a decision, and is ignored.
 */
export const RELEASE_FLOOR_MS = 2_000;

/** The open release window: what opened it, and when. */
export interface ReleaseWindow {
    /** `button`: «Звільнити стіл» pressed. `held`: the holder's own badge scanned. */
    source: 'button' | 'held';
    /** The sentence the wall shows while it waits. */
    text: string;
    since: number;
}

const RELEASE_ASK = 'Відскануйте свій бейдж, щоб звільнити стіл';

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
    /** «КЯ-7»: the window in which the next badge scan frees the table, or null. */
    release: ReleaseWindow | null;
    /** «Звільнити стіл» on the wall: the next badge scan, within 15 s, frees the table. */
    askRelease: () => void;
    /** Close the window without freeing anything. */
    cancelRelease: () => void;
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
 *
 * Since «КЯ-7» (25.10.2026) the holder frees the table with the same badge,
 * in two steps and never one. Their badge at their own table answers `held`
 * and opens a 15-second window; a second scan 2–15 s later is sent with
 * `release` and frees it. A scan under 2 s is the same badge still under
 * the scanner and is ignored; after 15 s the window closes silently.
 * «Звільнити стіл» on the wall opens the same window, and there the next
 * scan frees it at once — the button already was the first step. The
 * `held` answer does not open the cabinet: the window's sentence has to be
 * seen, and «Мій кабінет» is one press away.
 */
export function useBadgeSeat({ code, onSeated }: BadgeSeatOptions): BadgeSeat {
    const queryClient = useQueryClient();
    const [notice, setNotice] = useState<{ text: string; id: number } | null>(null);
    const [occupant, setOccupant] = useState<BoundWorker | null>(null);
    const [occupantChanged, setOccupantChanged] = useState(false);
    const heldBadge = useRef<string | null>(null);
    const [release, setRelease] = useState<ReleaseWindow | null>(null);
    // The scan handler reads the window from a ref: the burst can land
    // between a state update and the render that would pass it in.
    const releaseRef = useRef<ReleaseWindow | null>(null);
    const noticeId = useRef(0);

    const onSeatedRef = useRef(onSeated);
    useEffect(() => {
        onSeatedRef.current = onSeated;
    }, [onSeated]);

    const openRelease = useCallback((next: ReleaseWindow | null) => {
        releaseRef.current = next;
        setRelease(next);
    }, []);

    const forget = useCallback(() => {
        heldBadge.current = null;
        setOccupant(null);
        setOccupantChanged(false);
    }, []);

    const seat = useMutation({
        // «АУ-1»: a badge read offline is refused now. Paused, it blocked every
        // later badge and took the table when the link came back, for somebody
        // who may have gone home.
        networkMode: 'always',
        /** `displaceFor` null: take a free table. A worker id: displace that person only. */
        mutationFn: ({
            badge,
            displaceFor,
            freeTable = false,
        }: {
            badge: string;
            displaceFor: number | null;
            freeTable?: boolean;
        }) =>
            authApi.stationBadge({
                code: badge,
                workplace_code: code,
                ...(displaceFor === null
                    ? {}
                    : { displace: true, expected_occupant_id: displaceFor }),
                ...(freeTable ? { release: true } : {}),
            }),
        onMutate: () => setNotice(null),
        onSuccess: (result, { displaceFor }) => {
            // Whatever came back answers the window: it is closed, and a
            // `held` answer opens a fresh one below.
            openRelease(null);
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
            if (result.result === 'held') {
                openRelease({
                    source: 'held',
                    text: result.message ?? RELEASE_ASK,
                    since: Date.now(),
                });
                return;
            }
            if (result.result === 'released') return;
            if (result.binding) onSeatedRef.current(result.binding.worker_id);
        },
        onError: (refusal) => {
            openRelease(null);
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
            const armed = releaseRef.current;
            if (armed !== null) {
                const waited = Date.now() - armed.since;
                if (armed.source === 'held' && waited < RELEASE_FLOOR_MS) return;
                if (waited <= RELEASE_WINDOW_MS) {
                    setOccupant(null);
                    setOccupantChanged(false);
                    mutate({ badge: scanned.code, displaceFor: null, freeTable: true });
                    return;
                }
                openRelease(null);
            }
            // A second badge on the occupied step is a new question about the
            // table, not an answer to the first one.
            heldBadge.current = scanned.code;
            setOccupant(null);
            setOccupantChanged(false);
            mutate({ badge: scanned.code, displaceFor: null });
        },
        [isPending, mutate, openRelease],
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

    // The window closes by itself, saying nothing: nothing was asked of the
    // server, so there is nothing to report.
    useEffect(() => {
        if (!release) return;
        const left = RELEASE_WINDOW_MS - (Date.now() - release.since);
        const timer = window.setTimeout(
            () => {
                if (releaseRef.current === release) openRelease(null);
            },
            Math.max(0, left),
        );
        return () => window.clearTimeout(timer);
    }, [release, openRelease]);

    const askRelease = useCallback(() => {
        setNotice(null);
        openRelease({ source: 'button', text: RELEASE_ASK, since: Date.now() });
    }, [openRelease]);

    const cancelRelease = useCallback(() => openRelease(null), [openRelease]);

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
        release,
        askRelease,
        cancelRelease,
    };
}
