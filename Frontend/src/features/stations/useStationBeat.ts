import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { productionApi, type PcBeatBody } from '@/api/production.api';

import {
    beatFacts,
    clockDriftSeconds,
    DECLARE_MAX,
    noteBeatAnswered,
    outboxState,
    setOutboxBeat,
} from './scanOutbox';
import { recordTabletMove, writeHomedCode } from './stationHoming';
import { startTouchCounter, takeTouches } from './touchCounter';
import { freshId, runsOnTablet, useTabletBeat } from './useTabletBeat';

/**
 * The station page's heartbeat, on whatever it runs on («О-4b» door 2,
 * generalised from the tablet's «Т-2b»).
 *
 * A tablet beats as a tablet (`useTabletBeat`, unchanged): its row on
 * «Пристрої», its charge, its two commands. A PC beats as a page: once a
 * minute and on every load it says which table it shows, so «Пристрої» can
 * name the table each PC stands at — the agent's report cannot since «О-4»
 * made the kiosk unit instance-less — and the beat's answer carries the one
 * command a PC page takes, «go to this table».
 *
 * The move is executed exactly as a sticker executes it (`useStationHoming`):
 * the code is written to the page's storage, so the next boot opens the new
 * table, and the page navigates there. Its next beat — on that load — reports
 * the new code, which is what ends «Перенесення надіслано» on the panel.
 *
 * «СК-20»: the PC beat also says how many scans the page still holds and how
 * far its clock is from the server's (the latest scan answer's
 * `drift_seconds`), which «Пристрої» draws as «Стіл w1_0: 3 у черзі». And the
 * beat of a seated page is the one the scan outbox sends before every flush
 * (`setOutboxBeat`): only a beat the server answered closes the break in
 * contact inside which the queued times are believed.
 *
 * «СК-29»: the answer names the kiosk identity the beat came under; the hook
 * returns it, and the station prints it in its corner, so the admin compares
 * it with the PC's row on «Пристрої» before «Закріпити». A page with no
 * cookie returns null. A tablet's beat does the same since «СК-38», and a move
 * from «Пристрої» takes the tablet where it takes a PC: its code into storage,
 * then the route; `recordTabletMove` also notes the table it left.
 */

export type StationBeatKind = 'tablet' | 'pc';

/** `station_pages.PAGE_BEAT_SECONDS` on the server, kept in step by hand. */
export const PC_BEAT_MS = 60_000;
export const PC_DEVICE_ID_KEY = 'prometheya.pc.device_id';
/** The server's `station_pages.DEVICE_ID_RE`: no colon, so it is never mistaken for a key. */
const PC_DEVICE_ID_RE = /^[A-Za-z0-9._-]{8,64}$/;

/** What this page beats as: a tablet in Fully or Android, a PC otherwise. */
export function stationBeatKind(): StationBeatKind {
    return runsOnTablet() ? 'tablet' : 'pc';
}

/**
 * The id the PC page is known by, kept in the kiosk profile's storage beside
 * `station.code`. Storage that throws gives a fresh id each load: the page
 * then appears anew on the panel, and the old line expires in three minutes.
 */
export function pcDeviceId(): string {
    try {
        const kept = localStorage.getItem(PC_DEVICE_ID_KEY);
        if (kept && PC_DEVICE_ID_RE.test(kept)) return kept;
        const made = freshId();
        localStorage.setItem(PC_DEVICE_ID_KEY, made);
        return made;
    } catch {
        return freshId();
    }
}

/**
 * `code` is null on the bare `/station` of a PC that knows no table yet
 * («О-4c»): the page then beats to the LAN-only route, which needs no kiosk
 * cookie — none can exist before a table — and «Пристрої» can seat it with
 * «Перенести на стіл…». A tablet with no table does not beat here: the bare
 * `/station` beats through `useTabletHome` («СК-38»), and a table that has
 * disappeared under an old address stays silent, as it always was.
 * `screenMark` is the view's `tablet_screen_mark` («Т-13a»), for the tablet.
 */
export function useStationBeat(
    kind: StationBeatKind,
    code: string | null,
    commandWaiting: boolean,
    screenMark: string | null = null,
): string | null {
    const navigate = useNavigate();
    const [kioskId, setKioskId] = useState<string | null>(null);

    const moveTablet = useCallback(
        (toCode: string) => {
            recordTabletMove(code, toCode);
            void navigate(`/station/${toCode}`, { replace: true });
        },
        [code, navigate],
    );
    const tabletKioskId = useTabletBeat(
        code ?? '',
        commandWaiting,
        kind === 'tablet' && code !== null,
        moveTablet,
        screenMark,
    );

    useEffect(() => {
        // A tablet never beats as a page: one machine, one line on the panel.
        if (kind !== 'pc' || runsOnTablet()) return;
        const stopTouches = startTouchCounter();
        let stopped = false;
        // The beat on the wire: the outbox asking for one while it flies
        // waits for that one rather than sending a second.
        let inFlight: Promise<boolean> | null = null;

        // «СК-20»: the count, the drift and — while anything is held — the
        // held scans' ids in FIFO order (P-32 amendment 4). «СК-56»: at most
        // the server's 500 of the 3 000 a page may hold; a longer list would
        // be refused whole, and with it the beat the flush waits for. The
        // flush's pace keeps every replayed row among the ids a minute's beat
        // has named (`FLUSH_PER_WINDOW` in `scanOutbox.ts`).
        const seatedBeat = (body: PcBeatBody): PcBeatBody => {
            const rows = outboxState().rows;
            return {
                ...body,
                ...beatFacts(),
                clock_drift_seconds: clockDriftSeconds(),
                ...(rows.length > 0
                    ? { outbox_ids: rows.slice(0, DECLARE_MAX).map((row) => row.client_id) }
                    : {}),
            };
        };

        const run = async (): Promise<boolean> => {
            try {
                // «Т-6a»: the clicks since the last beat; a lost beat loses them.
                const body = { device_id: pcDeviceId(), touches: takeTouches() };
                // «СК-20»: a seated page says what it holds; an unseated one
                // has no table to scan at, so nothing to say.
                const answer =
                    code === null
                        ? await productionApi.pcBeatUnseated(body)
                        : await productionApi.pcBeat(code, seatedBeat(body));
                if (code !== null) noteBeatAnswered();
                if (!stopped && answer.kiosk_id !== undefined) setKioskId(answer.kiosk_id);
                const target = answer.command?.move_to;
                if (!stopped && target && target !== code) {
                    writeHomedCode(target);
                    void navigate(`/station/${target}`, { replace: true });
                }
                return true;
            } catch {
                // The next beat tries again; a page that stays silent is what
                // «Сторінку не бачили понад 3 хв» on the panel is for.
                return false;
            }
        };

        const beat = (): Promise<boolean> => {
            if (stopped) return Promise.resolve(false);
            inFlight ??= run().finally(() => {
                inFlight = null;
            });
            return inFlight;
        };

        // «СК-20c»: the id this beat sends rides on every scan, so the
        // server can match a queued scan to the beat that declared it.
        if (code !== null) setOutboxBeat(beat, pcDeviceId());
        void beat();
        const timer = setInterval(() => void beat(), PC_BEAT_MS);
        return () => {
            stopped = true;
            clearInterval(timer);
            stopTouches();
            if (code !== null) setOutboxBeat(null);
        };
    }, [kind, code, navigate]);

    return kind === 'pc' ? kioskId : tabletKioskId;
}
