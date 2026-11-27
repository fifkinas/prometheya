import { useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import type { ScanSource, StationView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import LastScanFeedback, { type StationFeedback } from './LastScanFeedback';
import { deliver } from './scanOutbox';
import { useArticleWatch } from './scanWatch';
import { PACKED_TODAY } from './stationDayText';
import { stationErrorText } from './stationErrors';
import { isStationGesture } from './scans';
import { useFreeTableTile } from './stationLogin';
import { LoginQrTile } from './StationLoginQrCard';
import StationWorkArea from './StationWorkArea';
import { diagnosticFeedback, queuedFeedback, useOutboxAnswers } from './useOutbox';
import { useWedgeScanner } from './useWedgeScanner';

interface ScanVars {
    serial: string;
    source: ScanSource;
    /** Order of the scan on this screen, so a late answer cannot overwrite a newer one. */
    seq: number;
}

/**
 * The packing table («ЗВ-3», P-127 §1): scan a pack, see it counted.
 *
 * The welding screen without what packing does not have, and nothing added:
 * no «Брак» (a bad pack goes back to «ВТК», and the server refuses a verdict
 * here), no label (the scan prints nothing). The norm ring, the clock and the
 * runs are not hidden here: the server sends no `day` and no `norm_clock` for
 * a packing table, so the person column draws neither — the screen follows
 * the table's kind, never a flag of its own.
 */
export default function PackingStation({ code, view }: { code: string; view: StationView }) {
    const queryClient = useQueryClient();
    const [feedback, setFeedback] = useState<StationFeedback | null>(null);
    const lastSent = useRef(0);
    const lastShown = useRef(0);
    const watchArticle = useArticleWatch(view.last_scan);

    // Two scans can be in flight at once; the figure must be the pack scanned last.
    const isNewest = (seq: number) => {
        if (seq < lastShown.current) return false;
        lastShown.current = seq;
        return true;
    };

    // «СК-20»: the flush's answer to a scan kept on this device.
    useOutboxAnswers(setFeedback);

    const scan = useMutation({
        mutationFn: ({ serial, source }: ScanVars) =>
            deliver({ kind: 'scan', serial, workplace_code: code, source }),
        onSuccess: (delivery, { serial, seq }) => {
            if (!isNewest(seq)) return;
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
            const changedFrom = watchArticle(result);
            const kind = result.credited ? 'result' : 'unattributed';
            setFeedback({ kind, result, at: Date.now(), changedFrom });
        },
        onError: (error, { serial, seq }) => {
            if (!isNewest(seq)) return;
            setFeedback({
                kind: 'refusal',
                serial,
                message: stationErrorText(error),
                at: Date.now(),
            });
        },
        onSettled: () =>
            void queryClient.invalidateQueries({ queryKey: productionKeys.station(code) }),
    });

    const { notice } = useWedgeScanner({
        enabled: true,
        notices: true,
        onScan: (serial) => {
            // A table sticker and a badge are the station's own business.
            if (isStationGesture(serial)) return;
            lastSent.current += 1;
            scan.mutate({ serial, source: 'station', seq: lastSent.current });
        },
    });

    const freeTile = useFreeTableTile(view.binding !== null);

    return (
        <StationWorkArea view={view}>
            <LastScanFeedback
                feedback={feedback}
                lastScan={view.last_scan}
                notice={notice}
                counters={
                    view.binding ? [] : [{ label: PACKED_TODAY, value: view.today.packed ?? 0 }]
                }
                idle={freeTile ? <LoginQrTile /> : undefined}
                stage={view.effective_kind ?? view.workplace.station_kind}
            />
        </StationWorkArea>
    );
}
