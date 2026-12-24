import { useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError } from '@/api/client';
import { productionApi, type StationView, type TestResultBody } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Modal } from '@/components/ui';
import LastScanFeedback from './LastScanFeedback';
import { deliver } from './scanOutbox';
import { scanOfSitting, usePersonFeedback, useSittingReset } from './sitting';
import { useArticleWatch } from './scanWatch';
import { stationErrorText } from './stationErrors';
import { isStationGesture } from './scans';
import { DefectButton } from './StationButton';
import { useFreeTableTile } from './stationLogin';
import { LoginQrTile } from './StationLoginQrCard';
import { CHOICE_BASE, CHOICE_OFF, CHOICE_ON, STATION_ACTIONS } from './stationStyles';
import StationWorkArea from './StationWorkArea';
import { diagnosticFeedback, queuedFeedback, useOutboxAnswers } from './useOutbox';
import { useWedgeScanner } from './useWedgeScanner';

// The inspection bench's own stage (`core.defects.QC_STAGE`), which is where a
// unit refused at this table was caught unless the tester says otherwise.
const QC_STAGE = 'ВТК';

interface VerdictVars {
    body: Omit<TestResultBody, 'workplace_code'>;
    /** Order of the scan on this screen, so a late answer cannot overwrite a newer one. */
    seq: number;
    /** «Р-27r»: the sitting the verdict was sent under. */
    sitting: string;
}

interface TestingStationProps {
    code: string;
    view: StationView;
}

/**
 * The «ВТК» bench («СК-15», owner 29.10.2026): the scan IS «Готово».
 *
 * A packer scans a pack and boxes it; a tester tests first and scans after
 * the decision — in both trades the scan comes once the pack is judged, so a
 * scan records the ok verdict at once, in the server's `POST /test-result`.
 * The server's chain rule stands: a pack not yet soldered is refused with its
 * own sentence, and nothing is recorded.
 *
 * «Брак» is pressed FIRST, as at every other table («КЯ-1»): it opens the
 * reasons and the stage, and the next scan is recorded as the defect, with
 * whatever was picked. Neither is required — the owner's rule since
 * 18.08.2026, a required reason gets answered with whatever sits at the top
 * of the list — and a tap on a reason writes nothing. A wrong «Готово» is
 * undone here the same way: «Брак», then the same pack again.
 */
export default function TestingStation({ code, view }: TestingStationProps) {
    const queryClient = useQueryClient();
    // «Р-27r» (P-176 D7): the last answer and an open «Брак» are the sitting
    // person's, and leave with them.
    const { sitting, feedback, setFeedback, isCurrent } = usePersonFeedback(view);
    const lastScan = scanOfSitting(view);
    const [defectOpen, setDefectOpen] = useState(false);
    const [reason, setReason] = useState<string | null>(null);
    const [stage, setStage] = useState<string | null>(null);
    const [defectError, setDefectError] = useState<string | null>(null);
    useSittingReset(sitting, () => {
        setDefectOpen(false);
        setReason(null);
        setStage(null);
        setDefectError(null);
    });
    const lastSent = useRef(0);
    const lastShown = useRef(0);
    const watchArticle = useArticleWatch(view.last_scan);

    const options = useQuery({
        queryKey: productionKeys.defectReasons(),
        queryFn: () => productionApi.getDefectReasons(),
        staleTime: 5 * 60_000,
    });
    const reasons = options.data?.reasons ?? [];
    const stages = options.data?.stages ?? [];
    // Derived, not stored: the list arrives after the dialog may already be
    // open, and a default written into state would have been written too early.
    const chosenStage = stage ?? (stages.includes(QC_STAGE) ? QC_STAGE : null);

    const openDefect = () => {
        setReason(null);
        setStage(null);
        setDefectError(null);
        setDefectOpen(true);
    };
    const closeDefect = () => {
        setDefectOpen(false);
        setDefectError(null);
    };

    // A packer scans faster than an answer may come back, and the answers
    // need not arrive in order: the serial on screen must be the pack scanned
    // last, so an answer older than the one shown is dropped (the welding
    // table's rule, review of 11.09.2026).
    const isNewest = (seq: number) => {
        if (seq < lastShown.current) return false;
        lastShown.current = seq;
        return true;
    };

    // Callbacks on the hook, not on `mutate`: a second scan can leave before
    // the first one answers, and React Query runs per-call callbacks only for
    // the latest call.
    // «СК-20»: the flush's answer to a verdict kept on this device.
    useOutboxAnswers(setFeedback);

    const verdict = useMutation({
        // «АУ-1»: the default holds the call while the device is offline, and the verdict
        // would never reach `deliver`, which keeps it.
        networkMode: 'always',
        // «СК-20»: an unanswered verdict — «Брак» with its reason included —
        // is kept on this device and comes back `queued`; only the server's
        // refusal, a full outbox or storage that cannot write reach `onError`.
        mutationFn: ({ body }: VerdictVars) =>
            deliver({ kind: 'test-result', ...body, workplace_code: code }),
        onSuccess: (delivery, { body, seq, sitting: sentUnder }) => {
            if (body.verdict === 'defect') closeDefect();
            if (!isCurrent(sentUnder) || !isNewest(seq)) return;
            if (delivery.status === 'queued') {
                setFeedback(queuedFeedback(delivery.row));
                return;
            }
            // «Р-27p»: the printer's test label — the scanner works, nothing recorded.
            if (delivery.status === 'diagnostic') {
                setFeedback(diagnosticFeedback(body.serial, delivery.detail));
                return;
            }
            const { result } = delivery;
            // «У-4»: a pack of another article than the one before is named.
            const changedFrom = watchArticle(result);
            setFeedback({ kind: 'result', result, at: Date.now(), changedFrom });
        },
        onError: (error, { body, seq, sitting: sentUnder }) => {
            const message = stationErrorText(error);
            // «КЯ-1»: a failure that is not the server's answer — since
            // «СК-20» only a full outbox or storage that cannot write, a
            // network failure is kept and comes back `queued` — leaves the
            // dialog open with the reason inside, and the next scan tries
            // again. A refusal is the server's word about this pack, and
            // its sentence says what to do instead.
            if (body.verdict === 'defect') {
                if (!(error instanceof ApiError)) {
                    setDefectError(message);
                    return;
                }
                closeDefect();
            }
            if (!isCurrent(sentUnder) || !isNewest(seq)) return;
            setFeedback({ kind: 'refusal', serial: body.serial, message, at: Date.now() });
        },
        onSettled: () =>
            void queryClient.invalidateQueries({ queryKey: productionKeys.station(code) }),
    });

    const send = (body: VerdictVars['body']) => {
        lastSent.current += 1;
        verdict.mutate({ body, seq: lastSent.current, sitting });
    };

    const defectPending = verdict.isPending && verdict.variables?.body.verdict === 'defect';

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
            if (defectOpen) {
                // One «Брак», one pack: a second scan while the first is on
                // its way would be a second defect nobody pressed for.
                if (defectPending) return;
                setDefectError(null);
                send({
                    serial,
                    verdict: 'defect',
                    ...(reason === null ? {} : { defect_reason: reason }),
                    ...(chosenStage === null ? {} : { defect_stage: chosenStage }),
                });
                return;
            }
            send({ serial, verdict: 'ok' });
        },
    });

    const freeTile = useFreeTableTile(view.binding !== null);

    return (
        <>
            <StationWorkArea view={view}>
                {/* With somebody at the table the counts are the person
                    column's «Стіл сьогодні» («Р-27»). */}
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
                                      label: 'Готово на цьому столі сьогодні',
                                      value: view.today.tested_ok,
                                  },
                                  {
                                      label: 'Брак на цьому столі сьогодні',
                                      value: view.today.tested_defect,
                                  },
                              ]
                    }
                    idle={freeTile ? <LoginQrTile /> : undefined}
                    stage={view.effective_kind ?? view.workplace.station_kind}
                />
            </StationWorkArea>

            <div className={STATION_ACTIONS}>
                {/* «Р-27n» (P-165 D6): «Брак» and the line about it only
                    while somebody holds the table. */}
                {view.binding && <DefectButton armed={defectOpen} onClick={openDefect} />}
                {/* What the scan does here, beside the one button, so the row
                    keeps its height. */}
                {view.binding && (
                    <p className="flex min-w-0 flex-1 items-center text-st-body text-ink-muted">
                        Скан записує «Готово». Для браку спершу натисніть «Брак», потім відскануйте
                        виріб.
                    </p>
                )}
            </div>

            <Modal
                isOpen={defectOpen}
                onClose={closeDefect}
                title="Брак: відскануйте виріб"
                size="lg"
                footer={
                    <Button variant="secondary" size="lg" onClick={closeDefect}>
                        Скасувати
                    </Button>
                }
            >
                <div className="flex flex-col gap-6">
                    <p className="text-lg font-semibold text-ink" aria-live="polite">
                        {defectPending
                            ? 'Записуємо брак…'
                            : 'Наступний скан запише брак. Причину й етап можна вибрати до скану.'}
                    </p>

                    <fieldset className="flex flex-col gap-3">
                        <legend className="overline mb-3">Причина</legend>
                        {options.isPending ? (
                            <p className="text-lg text-ink-muted">Завантаження причин браку…</p>
                        ) : options.isError ? (
                            <p role="alert" className="text-lg font-semibold text-danger">
                                {stationErrorText(options.error)}
                            </p>
                        ) : reasons.length === 0 ? (
                            <p className="text-lg text-ink-muted">
                                Довідник причин браку порожній. Брак запишеться без причини.
                            </p>
                        ) : (
                            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                                {reasons.map((r) => (
                                    <button
                                        key={r.id}
                                        type="button"
                                        aria-pressed={reason === r.code}
                                        className={`${CHOICE_BASE} ${reason === r.code ? CHOICE_ON : CHOICE_OFF}`}
                                        // A second tap takes the reason back:
                                        // the field is optional, so emptying
                                        // it has to stay possible.
                                        onClick={() => setReason(reason === r.code ? null : r.code)}
                                    >
                                        {r.code}
                                    </button>
                                ))}
                            </div>
                        )}
                    </fieldset>

                    {stages.length > 0 && (
                        <fieldset className="flex flex-col gap-3">
                            <legend className="overline mb-3">Де виявлено</legend>
                            <div className="flex flex-wrap gap-3">
                                {stages.map((s) => (
                                    <button
                                        key={s}
                                        type="button"
                                        aria-pressed={chosenStage === s}
                                        className={`${CHOICE_BASE} ${chosenStage === s ? CHOICE_ON : CHOICE_OFF}`}
                                        onClick={() => setStage(s)}
                                    >
                                        {s}
                                    </button>
                                ))}
                            </div>
                        </fieldset>
                    )}

                    {defectError && (
                        <p role="alert" className="text-lg font-semibold text-danger">
                            {defectError}
                        </p>
                    )}
                </div>
            </Modal>
        </>
    );
}
