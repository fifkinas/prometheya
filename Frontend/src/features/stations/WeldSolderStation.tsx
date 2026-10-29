import { useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { productionApi, type ScanSource, type StationView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { eventStageLabel } from '@/features/production/stageLabels';
import { lastSerialOf } from './floorDefect';
import LastScanFeedback, { type StationFeedback } from './LastScanFeedback';
import { useArticleWatch } from './scanWatch';
import { stationErrorText } from './stationErrors';
import { isStationGesture } from './scans';
import { StationButton } from './StationButton';
import { useFreeTableTile } from './stationLogin';
import { LoginQrTile } from './StationLoginQrCard';
import { STATION_ACTIONS, STATION_WORK_MAIN } from './stationStyles';
import { useFloorDefect } from './useFloorDefect';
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
    const [feedback, setFeedback] = useState<StationFeedback | null>(null);
    const [manual, setManual] = useState('');
    const inputRef = useRef<HTMLInputElement>(null);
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
    const scan = useMutation({
        mutationFn: ({ serial, source }: ScanVars) =>
            productionApi.scan({ serial, workplace_code: code, source }),
        onSuccess: (result, { serial, source, seq }) => {
            // Cleared only once the server took it, and only if the field
            // still holds that number: a refused one stays to be corrected.
            if (source === 'manual') setManual((now) => (now.trim() === serial ? '' : now));
            if (!isNewest(seq)) return;
            // «У-4»: a pack of another article on this rack is named, never refused.
            const changedFrom = watchArticle(result);
            setFeedback({ kind: 'result', result, at: Date.now(), changedFrom });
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
        // The counts below, and a 401 on a station whose password was changed
        // mid-shift: refetching is what moves the whole screen to the lock.
        onSettled: () =>
            void queryClient.invalidateQueries({ queryKey: productionKeys.station(code) }),
    });

    const send = (serial: string, source: ScanSource) => {
        lastSent.current += 1;
        scan.mutate({ serial, source, seq: lastSent.current });
    };

    const defect = useFloorDefect({
        code,
        kind,
        lastSerial: lastSerialOf(feedback, view.last_scan),
        setFeedback,
    });

    const { fieldKeyDown, notice } = useWedgeScanner({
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

    const manualSerial = manual.trim();
    const freeTile = useFreeTableTile(view.binding !== null);
    const manualPending = scan.isPending && scan.variables?.source === 'manual';

    return (
        <>
            <div className={STATION_WORK_MAIN}>
                {/* `today.printed` is plant-wide and the stage count is this
                    table's own: two different questions, so two labels that
                    say which is which. It counts labels minted, not packs
                    built: it carried the word for «assembled» until
                    19.09.2026, beside a figure that is real work («П-0»). */}
                <LastScanFeedback
                    feedback={feedback}
                    lastScan={view.last_scan}
                    notice={notice}
                    counters={[
                        { label: `${stageWord} на цьому столі сьогодні`, value: view.today[stage] },
                        { label: 'Надруковано етикеток сьогодні', value: view.today.printed },
                    ]}
                    idle={freeTile ? <LoginQrTile /> : undefined}
                />
            </div>

            <div className={STATION_ACTIONS}>
                {/* «КЯ-1»: a bad pack picked up here is put aside here, with
                    the same weight as the testing bench's «Брак». */}
                <StationButton tone="danger" className="min-w-[22vmin]" onClick={defect.open}>
                    Брак
                </StationButton>
                {defect.dialog}

                {/* For a label too scuffed to scan. The document-level scanner
                    leaves a focused field alone, so the field reads its own
                    keys for a scanner burst, and gives the focus back after
                    every submit: a field left holding it would take every
                    later scan as typing. */}
                <form
                    className="flex min-w-0 flex-1 items-stretch gap-[1.5vmin]"
                    onSubmit={(e) => {
                        e.preventDefault();
                        inputRef.current?.blur();
                        if (manualSerial === '') return;
                        send(manualSerial, 'manual');
                    }}
                >
                    <label
                        htmlFor="station-manual-serial"
                        className="flex max-w-[14ch] shrink-0 items-center text-st-body text-ink-muted"
                    >
                        Ввести серійний номер вручну
                    </label>
                    <input
                        id="station-manual-serial"
                        ref={inputRef}
                        inputMode="numeric"
                        autoComplete="off"
                        className="min-h-st-action w-full min-w-0 flex-1 rounded-md border-2 border-line-strong bg-surface px-[2vmin] text-st-header font-semibold tnum text-ink caret-accent focus:border-accent focus:outline-none"
                        value={manual}
                        onChange={(e) => setManual(e.target.value)}
                        onKeyDown={(e) => fieldKeyDown(e, setManual)}
                    />
                    <StationButton
                        type="submit"
                        disabled={manualSerial === ''}
                        isLoading={manualPending}
                    >
                        {`Записати «${stageWord}»`}
                    </StationButton>
                </form>
            </div>
        </>
    );
}
