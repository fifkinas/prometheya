import { useRef } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import type { ScanSource, StationView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { eventStageLabel } from '@/features/production/stageLabels';
import { lastSerialOf } from './floorDefect';
import LastScanFeedback from './LastScanFeedback';
import { deliver } from './scanOutbox';
import { useArticleWatch } from './scanWatch';
import { stationErrorText } from './stationErrors';
import { isStationGesture } from './scans';
import { DefectButton } from './StationButton';
import { useFreeTableTile } from './stationLogin';
import { LoginQrTile } from './StationLoginQrCard';
import { STATION_ACTIONS } from './stationStyles';
import StationWorkArea from './StationWorkArea';
import { scanOfSitting, usePersonFeedback } from './sitting';
import { useFloorDefect } from './useFloorDefect';
import { diagnosticFeedback, queuedFeedback, useOutboxAnswers } from './useOutbox';
import { useWedgeScanner } from './useWedgeScanner';

type ScanTask = 'welding' | 'soldering';

// The event a scan at this table records, which is also the count it shows.
const STAGE_OF = { welding: 'welded', soldering: 'soldered' } as const;

interface WeldSolderStationProps {
    code: string;
    view: StationView;
    kind: ScanTask;
}

interface ScanVars {
    serial: string;
    source: ScanSource;
    /** Order of the scan on this screen, so a late answer cannot overwrite a newer one. */
    seq: number;
    /** «Р-27r»: the sitting the scan was sent under. */
    sitting: string;
}

/**
 * A welding or a soldering table: scan a unit, see who it was credited to.
 *
 * The two trades share one screen because they do the same thing at the
 * station — one scan per unit, one stage per scan — and differ only in which
 * stage the server records, which it decides from the table's kind.
 *
 * Every answer lands in the feedback, refusals included, and in the server's
 * own words: the transition sentences name the cause and what to do, and a
 * paraphrase here would be a second wording to keep in step.
 */
export default function WeldSolderStation({ code, view, kind }: WeldSolderStationProps) {
    const queryClient = useQueryClient();
    // «Р-27r» (P-176 D7): the last answer is the sitting person's.
    const { sitting, feedback, setFeedback, isCurrent } = usePersonFeedback(view);
    const lastScan = scanOfSitting(view);
    const lastSent = useRef(0);
    const lastShown = useRef(0);
    const watchArticle = useArticleWatch(view.last_scan);

    const stage = STAGE_OF[kind];
    const stageWord = eventStageLabel(stage);

    // Two scans can be in flight at once, and their answers need not come back
    // in order. The figure must be the unit scanned last — the worker checks
    // it against the label in hand — so an answer older than the one on
    // screen is dropped (review of 11.09.2026).
    const isNewest = (seq: number) => {
        if (seq < lastShown.current) return false;
        lastShown.current = seq;
        return true;
    };

    // Callbacks on the hook, not on `mutate`: a second scan can leave before
    // the first one answers, and React Query runs per-call callbacks only for
    // the latest call — the first unit's answer would never reach the screen.
    // «СК-20»: the flush's answer to a scan kept on this device.
    useOutboxAnswers(setFeedback);

    const scan = useMutation({
        // «АУ-1»: the default holds the call while the device is offline, and the scan
        // would never reach `deliver`, which keeps it.
        networkMode: 'always',
        // «СК-20»: an unanswered scan is kept on this device and comes back
        // `queued`; only the server's refusal reaches `onError`.
        mutationFn: ({ serial, source }: ScanVars) =>
            deliver({ kind: 'scan', serial, workplace_code: code, source }),
        onSuccess: (delivery, { serial, seq, sitting: sentUnder }) => {
            if (!isCurrent(sentUnder) || !isNewest(seq)) return;
            if (delivery.status === 'queued') {
                setFeedback(queuedFeedback(delivery.row));
                return;
            }
            // «Р-27p»: the printer's test label — the scanner works, nothing recorded.
            if (delivery.status === 'diagnostic') {
                setFeedback(diagnosticFeedback(serial, delivery.detail));
                return;
            }
            const { result } = delivery;
            // «У-4»: a pack of another article on this rack is named, never refused.
            const changedFrom = watchArticle(result);
            // «КЯ-13»: nobody at the table is said in amber, not as a credit.
            const kind = result.credited ? 'result' : 'unattributed';
            setFeedback({ kind, result, at: Date.now(), changedFrom });
        },
        onError: (error, { serial, seq, sitting: sentUnder }) => {
            if (!isCurrent(sentUnder) || !isNewest(seq)) return;
            setFeedback({
                kind: 'refusal',
                serial,
                message: stationErrorText(error),
                at: Date.now(),
            });
        },
        // The counts below, and a 401 on a station whose password was changed
        // mid-shift: refetching is what moves the whole screen to the lock.
        onSettled: () =>
            void queryClient.invalidateQueries({ queryKey: productionKeys.station(code) }),
    });

    const send = (serial: string, source: ScanSource) => {
        lastSent.current += 1;
        scan.mutate({ serial, source, seq: lastSent.current, sitting });
    };

    const defect = useFloorDefect({
        code,
        kind,
        lastSerial: lastSerialOf(feedback, lastScan),
        setFeedback,
        sitting,
    });

    const { notice } = useWedgeScanner({
        enabled: true,
        notices: true,
        onScan: (serial) => {
            // A table sticker («О-4») and a badge («Т-1») are the station's
            // own business: a child subscribes to the document before its
            // parent does, so this handler reads the burst first, and
            // passing it on would come back as the server's malformed-serial
            // refusal over a table that is working.
            if (isStationGesture(serial)) return;
            // «КЯ-1»: while «Брак» is open a scan names the pack in the
            // form; recording a stage on it would be the opposite of what
            // the person is doing.
            if (defect.isOpen) {
                defect.takeScan(serial);
                return;
            }
            send(serial, 'station');
        },
    });

    const freeTile = useFreeTableTile(view.binding !== null);

    return (
        <>
            <StationWorkArea view={view}>
                {/* This table's own stage count only. The plant-wide labels
                    figure that stood beside it said nothing a welder acts on
                    (owner, 29.10.2026). With somebody at the table it is the
                    person column's «Стіл сьогодні» («Р-27»). */}
                <LastScanFeedback
                    feedback={feedback}
                    lastScan={lastScan}
                    notice={notice}
                    sitting={sitting}
                    counters={
                        view.binding
                            ? []
                            : [
                                  {
                                      label: `${stageWord} на цьому столі сьогодні`,
                                      value: view.today[stage],
                                  },
                              ]
                    }
                    idle={freeTile ? <LoginQrTile /> : undefined}
                    foundAt={kind}
                    stage={view.effective_kind ?? view.workplace.station_kind}
                />
            </StationWorkArea>

            <div className={STATION_ACTIONS}>
                {/* «КЯ-1»: a bad pack picked up here is put aside here, with
                    the same weight as the testing bench's «Брак». The manual
                    serial field that stood beside it is gone (owner,
                    29.10.2026): nobody types ten digits at a bench, so a
                    label that will not scan is not recorded here. «Р-27n»
                    (P-165 D6): only while somebody holds the table. */}
                {view.binding && <DefectButton armed={defect.isOpen} onClick={defect.open} />}
                {defect.dialog}
            </div>
        </>
    );
}
