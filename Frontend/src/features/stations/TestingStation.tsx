import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError } from '@/api/client';
import { productionApi, type StationView, type TestResultBody } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Modal } from '@/components/ui';
import LastScanFeedback, { type StationFeedback } from './LastScanFeedback';
import { useArticleWatch } from './scanWatch';
import { stationErrorText } from './stationErrors';
import { isStationGesture } from './scans';
import { StationButton } from './StationButton';
import { useFreeTableTile } from './stationLogin';
import { LoginQrTile } from './StationLoginQrCard';
import {
    CHOICE_BASE,
    CHOICE_OFF,
    CHOICE_ON,
    FEEDBACK_SERIAL,
    STATION_ACTIONS,
    STATION_WORK_MAIN,
} from './stationStyles';
import { useWedgeScanner } from './useWedgeScanner';

// The inspection bench's own stage (`core.defects.QC_STAGE`), which is where a
// unit refused at this table was caught unless the tester says otherwise.
const QC_STAGE = 'ВТК';

type VerdictVars = Omit<TestResultBody, 'workplace_code'>;

interface TestingStationProps {
    code: string;
    view: StationView;
}

/**
 * The «ВТК» bench: scan a unit, then say what it is — «Готово» or «Брак».
 *
 * The scan itself records nothing. The verdict does, in one request that
 * carries the serial, so a unit scanned and put down untested stays exactly
 * where it was. A second scan before a verdict replaces the unit on the
 * screen: the tester has picked up another one.
 *
 * «Брак» opens the reasons as large tap targets and the stage it came from,
 * with «ВТК» chosen. Neither is required — the owner's rule since 18.08.2026, a
 * required reason gets answered with whatever sits at the top of the list —
 * and the defect is written only by its own button, never by a tap on a
 * reason, because a gloved mis-tap there is not something the station can
 * take back.
 */
export default function TestingStation({ code, view }: TestingStationProps) {
    const queryClient = useQueryClient();
    const [pending, setPending] = useState<string | null>(null);
    const [feedback, setFeedback] = useState<StationFeedback | null>(null);
    const [defectOpen, setDefectOpen] = useState(false);
    const [reason, setReason] = useState<string | null>(null);
    const [stage, setStage] = useState<string | null>(null);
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

    const closeDefect = () => {
        setDefectOpen(false);
        setReason(null);
        setStage(null);
    };

    const verdict = useMutation({
        mutationFn: (body: VerdictVars) =>
            productionApi.testResult({ ...body, workplace_code: code }),
        onSuccess: (result) => {
            // «У-4»: a pack of another article than the one before is named.
            const changedFrom = watchArticle(result);
            setFeedback({ kind: 'result', result, at: Date.now(), changedFrom });
            setPending(null);
            closeDefect();
        },
        onError: (error, body) => {
            setFeedback({
                kind: 'refusal',
                serial: body.serial,
                message: stationErrorText(error),
                at: Date.now(),
            });
            // A refusal is the server's answer about this unit, and its
            // sentence says what to do instead; a network failure is not an
            // answer, and the unit stays up for another try.
            if (error instanceof ApiError) setPending(null);
            closeDefect();
        },
        onSettled: () =>
            void queryClient.invalidateQueries({ queryKey: productionKeys.station(code) }),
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
            // The open dialog names the unit it is about; swapping that unit
            // under the tester's hand would file the defect against the wrong
            // one. The scanner still swallows the Enter, so the scan cannot
            // press a button inside the dialog either.
            if (defectOpen || verdict.isPending) return;
            setPending(serial);
        },
    });

    const freeTile = useFreeTableTile(view.binding !== null);

    const submitDefect = () => {
        if (pending === null) return;
        verdict.mutate({
            serial: pending,
            verdict: 'defect',
            ...(reason === null ? {} : { defect_reason: reason }),
            ...(chosenStage === null ? {} : { defect_stage: chosenStage }),
        });
    };

    // The pack under test takes the tile's place («СК-17»): it is not an
    // answer yet, only the serial the two buttons below will be about.
    const lead =
        pending === null ? null : (
            <div className="flex shrink-0 flex-col gap-[1vmin] rounded-lg border-2 border-accent bg-surface px-[2.5vmin] py-[1.5vmin]">
                <span className="overline">Виріб на перевірці</span>
                <p className={`${FEEDBACK_SERIAL} text-ink`}>{pending}</p>
                <p className="text-st-body text-ink-muted">Натисніть «Готово» або «Брак».</p>
            </div>
        );

    return (
        <>
            <div className={STATION_WORK_MAIN}>
                <LastScanFeedback
                    feedback={feedback}
                    lastScan={view.last_scan}
                    notice={notice}
                    lead={lead}
                    counters={[
                        { label: 'Готово на цьому столі сьогодні', value: view.today.tested_ok },
                        { label: 'Брак на цьому столі сьогодні', value: view.today.tested_defect },
                    ]}
                    idle={freeTile ? <LoginQrTile /> : undefined}
                />
            </div>

            <div className={STATION_ACTIONS}>
                <StationButton
                    tone="danger"
                    className="min-w-[22vmin] flex-1"
                    disabled={pending === null || verdict.isPending}
                    onClick={() => setDefectOpen(true)}
                >
                    Брак
                </StationButton>
                <StationButton
                    tone="success"
                    className="min-w-[22vmin] flex-1"
                    disabled={pending === null}
                    isLoading={verdict.isPending}
                    onClick={() => {
                        if (pending !== null) verdict.mutate({ serial: pending, verdict: 'ok' });
                    }}
                >
                    Готово
                </StationButton>
                {/* A disabled pair says why, rather than refusing in silence;
                    beside the buttons, so the row keeps its height. */}
                {pending === null && (
                    <p className="flex min-w-0 flex-[2] items-center text-st-body text-ink-muted">
                        Відскануйте виріб, щоб записати результат перевірки.
                    </p>
                )}
            </div>

            <Modal
                isOpen={defectOpen && pending !== null}
                onClose={closeDefect}
                title={`Брак: ${pending ?? ''}`}
                size="lg"
                footer={
                    <Button
                        variant="danger"
                        size="lg"
                        onClick={submitDefect}
                        isLoading={verdict.isPending}
                    >
                        Записати брак
                    </Button>
                }
            >
                <div className="flex flex-col gap-6">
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
                </div>
            </Modal>
        </>
    );
}
