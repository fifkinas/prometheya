import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';

import { ApiError } from '@/api/client';
import { productionApi } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import type { RaiseScanFlash } from './scanFlashCue';
import { stationErrorText } from './stationErrors';
import { REHOME_WINDOW_MS, tableCodeFromScan, writeHomedCode } from './stationHoming';
import { useWedgeScanner } from './useWedgeScanner';

/**
 * Moving a station PC to another table, with its own scanner («О-4»).
 *
 * The unit no longer carries the table code, so the PC has to be told which
 * bench it stands at, and the only thing on a bench that knows is the sticker
 * taped to it. The rules, and why each one exists:
 *
 *  - a PC that has never been told homes on the first sticker it reads: there
 *    is nothing to lose and nobody to interrupt;
 *  - a PC that already stands somewhere asks for a second scan of the SAME
 *    sticker within ten seconds, because a sticker brushed by a scanner aimed
 *    at a pack must not walk the screen off the bench;
 *  - a PC whose table is held by somebody refuses outright: the person is
 *    working, their scans are being credited, and a screen that left mid-shift
 *    would take the table's stage with it;
 *  - its own sticker says so rather than starting anything.
 *
 * The scanner is armed at the top of the station, so every burst reaches this
 * hook first and a sticker never becomes a scan. It also reaches the work
 * screen below, which drops anything this hook would claim — child effects
 * subscribe before their parent's, and without that guard a sticker would go
 * to the server as a malformed serial.
 */

export interface PendingMove {
    /** The table the second scan would move this PC to. */
    code: string;
    label: string;
    secondsLeft: number;
}

export interface StationHoming {
    /** One sentence about the last sticker, or null when there is nothing to say. */
    notice: string | null;
    pending: PendingMove | null;
    /** Clears the sentence, for a screen that has a newer one of its own to say. */
    dismiss: () => void;
}

interface StationHomingOptions {
    /** The table this PC stands at; empty on a PC that has never been told. */
    code: string;
    /** That table's own name, for the refusal a bound person's table earns. */
    label: string | null;
    /** Whoever holds the current table, when anybody does. */
    occupiedBy: string | null;
    /**
     * The station's whole-screen flash («СК-14»): green when a sticker homes
     * the page, red with the sentence when a sticker is refused. The prompt
     * for a second scan and «this table's own sticker» flash nothing — the
     * first is half a move, the second moved nothing.
     */
    flash?: RaiseScanFlash | undefined;
}

export function useStationHoming({
    code,
    label,
    occupiedBy,
    flash,
}: StationHomingOptions): StationHoming {
    const navigate = useNavigate();
    const queryClient = useQueryClient();

    const [notice, setNotice] = useState<{ text: string; id: number } | null>(null);
    const [pending, setPending] = useState<PendingMove | null>(null);

    // The scan handler is built once and would otherwise hold the first
    // render's table and occupant — the two values that decide what a sticker
    // does. Read through refs, so the answer is the screen's, not the past's.
    const table = useRef({ code, label, occupiedBy });
    useEffect(() => {
        table.current = { code, label, occupiedBy };
    }, [code, label, occupiedBy]);

    const flashRef = useRef(flash);
    useEffect(() => {
        flashRef.current = flash;
    }, [flash]);

    const noticeId = useRef(0);
    const pendingCode = useRef<string | null>(null);

    const say = useCallback((text: string) => {
        noticeId.current += 1;
        setNotice({ text, id: noticeId.current });
    }, []);

    const refuse = useCallback(
        (text: string) => {
            say(text);
            flashRef.current?.({ tone: 'refused', text });
        },
        [say],
    );

    const home = useCallback(
        (target: string) => {
            flashRef.current?.({ tone: 'accepted', text: null });
            writeHomedCode(target);
            pendingCode.current = null;
            setPending(null);
            setNotice(null);
            void navigate(`/station/${target}`, { replace: true });
        },
        [navigate],
    );

    const onScan = useCallback(
        (text: string) => {
            const target = tableCodeFromScan(text);
            // Not a sticker: a pack's serial, and the work screen's business.
            if (target === null) return;

            const here = table.current;
            if (target === here.code) {
                pendingCode.current = null;
                setPending(null);
                say('Це наклейка цього столу.');
                return;
            }

            void (async () => {
                let view;
                try {
                    view = await queryClient.fetchQuery({
                        queryKey: productionKeys.station(target),
                        queryFn: () => productionApi.getStation(target),
                        // No retries: a sticker is answered while the person
                        // is still holding the scanner, and a wrong code must
                        // say so at once rather than three attempts later.
                        retry: false,
                        staleTime: REHOME_WINDOW_MS,
                    });
                } catch (error) {
                    pendingCode.current = null;
                    setPending(null);
                    refuse(
                        error instanceof ApiError && error.status === 404
                            ? `Стіл «${target}» не знайдено — перевірте наклейку.`
                            : stationErrorText(error),
                    );
                    return;
                }

                // Nothing is stored yet, so there is nobody to interrupt and
                // nothing to confirm: the first sticker seats the PC.
                if (here.code === '') {
                    home(target);
                    return;
                }

                if (here.occupiedBy) {
                    pendingCode.current = null;
                    setPending(null);
                    refuse(
                        `Спершу звільніть стіл «${here.label ?? here.code}», потім переносьте ПК.`,
                    );
                    return;
                }

                if (pendingCode.current === target) {
                    home(target);
                    return;
                }

                pendingCode.current = target;
                setNotice(null);
                setPending({
                    code: target,
                    label: view.workplace.label_uk,
                    secondsLeft: Math.round(REHOME_WINDOW_MS / 1000),
                });
            })();
        },
        [home, queryClient, refuse, say],
    );

    useWedgeScanner({ enabled: true, onScan });

    // The countdown, one second at a time. Counted down rather than measured
    // against a clock, so the number on screen and the window the second scan
    // gets are the same thing and cannot drift apart.
    useEffect(() => {
        if (!pending) return;
        const timer = setTimeout(() => {
            // The window closes inside the tick, not on the next pass of this
            // effect: a state change in an effect body cascades a render, and
            // the second scan's window and the number on screen must end
            // together anyway.
            if (pending.secondsLeft <= 1) {
                pendingCode.current = null;
                setPending((prev) => (prev?.code === pending.code ? null : prev));
                return;
            }
            setPending((prev) =>
                prev?.code === pending.code ? { ...prev, secondsLeft: prev.secondsLeft - 1 } : prev,
            );
        }, 1000);
        return () => clearTimeout(timer);
    }, [pending]);

    // A sentence about a sticker is about that moment. Left on the wall it
    // would be read as the state of the table an hour later. The bare
    // `/station` has no table to misdescribe, and the person who scanned may
    // have walked off to fetch the brigadier: there it stays until the next
    // scan («О-4d»).
    useEffect(() => {
        if (!notice || code === '') return;
        const timer = setTimeout(() => {
            setNotice((prev) => (prev?.id === notice.id ? null : prev));
        }, REHOME_WINDOW_MS);
        return () => clearTimeout(timer);
    }, [notice, code]);

    // The bare `/station` says its own sentence about a burst that was not a
    // sticker («О-4d»); this hook's last one gives way to it.
    const dismiss = useCallback(() => setNotice(null), []);

    return { notice: notice?.text ?? null, pending, dismiss };
}
