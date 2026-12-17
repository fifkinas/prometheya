import { useEffect, useRef, useState, type ReactNode } from 'react';

import type { ScanEvent, ScanResult, StationKind } from '@/api/production.api';
import { plural } from '@/lib/plural';
import { eventStageLabel, STATION_KIND_LABELS } from '@/features/production/stageLabels';
import { cardForSentence, guideCard, type GuideCardRef } from '@/features/guide/guide';
import { WhatToDo } from '@/features/guide/WhatToDo';
import { serialForPeople } from '@/lib/serial';
import type { FloorDefectKind } from './floorDefect';
import BatteryPreview from './BatteryPreview';
import ScanTile from './ScanTile';
import { useScanFlash, type ScanFlashCue } from './scanFlashCue';
import { playScanSound } from './scanSound';
import { noEnterScanText } from './stationErrors';
import OutboxList from './OutboxList';
import { useSinceSitting, useSittingReset } from './sitting';
import { surnameOf, useTightBox } from './useTightBox';
import { CHAIN_STUCK_TEXT, QUEUED_TEXT, chainWaitText, deliveredText } from './outboxWords';
import { STATION_SCROLL, TONE_TEXT, type FeedbackTone } from './stationStyles';
import type { ScannerNotice } from './useWedgeScanner';

/**
 * What the station last heard back, in this session.
 *
 * `at` is when it arrived here, and it is what restarts the colour hold: the
 * same serial refused twice in a row is two events on the screen, not one.
 *
 * `changedFrom` and `firstOfRun` are decided by the station when the answer
 * arrives («У-4»), not here in render: the article before is a fact about the
 * sequence of answers, which this card does not keep.
 */
export type StationFeedback =
    | {
          kind: 'result';
          result: ScanResult;
          at: number;
          /** The previous accepted scan's article, when it was another one. */
          changedFrom?: string | null | undefined;
          /** The first pack scanned of the run this table has just printed. */
          firstOfRun?: boolean | undefined;
          /**
           * «СК-20»: the answer came from the outbox's flush, not the beep —
           * `sentAt` is when this page got it. The line then says both times.
           */
          delivered?: { sentAt: number } | undefined;
      }
    /**
     * «КЯ-13»: recorded, and nobody holds the table — the answer's `credited`
     * is null. The pack went through; the line under it is amber and says why
     * nobody is paid for it, so the person sitting there signs in now and not
     * at the end of the day.
     */
    | {
          kind: 'unattributed';
          result: ScanResult;
          at: number;
          changedFrom?: string | null | undefined;
          firstOfRun?: boolean | undefined;
          delivered?: { sentAt: number } | undefined;
      }
    | { kind: 'refusal'; serial: string; message: string; at: number }
    /**
     * «Р-27p» (P-163 D4): the printer's test label. Nothing recorded and
     * nothing refused — the scanner works; `message` is the server's sentence.
     */
    | { kind: 'diagnostic'; serial: string; message: string; at: number }
    /**
     * «СК-20»: the server did not answer; the scan is kept on this device and
     * goes by itself. Amber, never green: nothing is recorded yet.
     * `waiting` is the chain rule's «retry in a minute» for it.
     */
    | {
          kind: 'queued';
          clientId: string;
          serial: string;
          at: number;
          waiting: { attempts: number; stuck: boolean } | null;
      }
    /** «КЯ-1»: «Брак» pressed at this table and written. */
    | { kind: 'defect'; result: ScanResult; at: number };

/** What a scan with nobody at the table is told («КЯ-13»). */
export const UNATTRIBUTED_LINE =
    'Записано, але нікому не зараховано - за столом нікого. Увійдіть бейджем або QR';

// Long enough to be seen from the next table, short enough that the colour
// belongs to the scan that caused it and not to the one after.
const HOLD_MS = 1000;

const KYIV_TIME = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
});

function timeOf(value: string | number): string {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? '' : KYIV_TIME.format(date);
}

interface Shown {
    serial: string;
    article: string | null;
    verdict: string | null;
    time: string;
    dateTime: string | null;
    message: string | null;
    /** «Р-27s»: the same line with the name cut to the surname, for a short column. */
    shortMessage: string | null;
    tone: FeedbackTone;
}

/** «Р-27s»: the credit sentence with the surname alone, when it is the server's usual one. */
function shortCredit(result: ScanResult): string | null {
    const name = result.credited?.full_name;
    if (!name || result.message !== `Зараховано: ${name}.`) return null;
    return `Зараховано: ${surnameOf(name)}.`;
}

/**
 * The word for a recorded stage, said by the table that recorded it («КЯ-10»).
 *
 * A defect found at a work table is stored as the testing bench's
 * `tested_defect` («КЯ-1»), whose word is «ВТК: брак» — which a welder never
 * said. `foundAt` is the work table this screen is; there the word names it,
 * «Зварювання: брак». The testing bench passes nothing and keeps «ВТК: брак».
 */
function verdictOf(stage: ScanEvent['stage'], foundAt: FloorDefectKind | undefined): string {
    if (stage === 'tested_defect' && foundAt) return `${STATION_KIND_LABELS[foundAt]}: брак`;
    return eventStageLabel(stage);
}

function shownOf(
    feedback: StationFeedback | null,
    lastScan: ScanEvent | null,
    foundAt: FloorDefectKind | undefined,
): Shown | null {
    if (feedback?.kind === 'result') {
        const { unit, event, credited, message } = feedback.result;
        return {
            serial: unit.serial,
            article: unit.battery_name,
            verdict: verdictOf(event.stage, foundAt),
            time: timeOf(event.scanned_at),
            dateTime: event.scanned_at,
            // The server's own sentence, verbatim: «Зараховано: …» or the
            // warning that nobody holds the table.
            message,
            shortMessage: shortCredit(feedback.result),
            tone: credited ? 'credited' : 'unbound',
        };
    }
    if (feedback?.kind === 'unattributed') {
        const { unit, event } = feedback.result;
        return {
            serial: unit.serial,
            article: unit.battery_name,
            verdict: verdictOf(event.stage, foundAt),
            time: timeOf(event.scanned_at),
            dateTime: event.scanned_at,
            message: UNATTRIBUTED_LINE,
            shortMessage: null,
            tone: 'unbound',
        };
    }
    if (feedback?.kind === 'defect') {
        const { unit, event } = feedback.result;
        return {
            serial: unit.serial,
            article: unit.battery_name,
            verdict: verdictOf(event.stage, foundAt),
            time: timeOf(event.scanned_at),
            dateTime: event.scanned_at,
            // The sentence is the band below, which stays until the next
            // scan: the pack has to reach the defect shelf, not a green tick.
            message: null,
            shortMessage: null,
            tone: 'idle',
        };
    }
    if (feedback?.kind === 'refusal' || feedback?.kind === 'queued') {
        return {
            serial: feedback.serial,
            article: null,
            verdict: null,
            // Nothing was recorded, so there is no server time to show; the
            // moment of the attempt is what the worker is looking for.
            time: timeOf(feedback.at),
            dateTime: null,
            message: feedback.kind === 'refusal' ? feedback.message : QUEUED_TEXT,
            shortMessage: null,
            tone: feedback.kind === 'refusal' ? 'refused' : 'unbound',
        };
    }
    // After a reload the session has heard nothing yet; the table's last
    // recorded event stands in, named plainly and without a colour, since it
    // is history rather than an answer to anything just done.
    if (lastScan) {
        return {
            serial: lastScan.serial,
            article: lastScan.battery_name,
            verdict: verdictOf(lastScan.stage, foundAt),
            time: timeOf(lastScan.scanned_at),
            dateTime: lastScan.scanned_at,
            message: lastScan.worker_name,
            shortMessage: lastScan.worker_name ? surnameOf(lastScan.worker_name) : null,
            tone: 'idle',
        };
    }
    return null;
}

/**
 * What the whole screen flashes for an answer («СК-14»): the card's own tone,
 * in two colours. A scan kept on the device flashes nothing: green would say
 * it went through, red that it was refused, and neither is true yet.
 */
function cueOf(feedback: StationFeedback): ScanFlashCue | null {
    switch (feedback.kind) {
        case 'queued':
            return null;
        case 'result':
        case 'unattributed':
            // «ВТК-1» (29.10.2026): a defect the testing bench recorded is red
            // with its sentence, as a defect written at a work table is since
            // «КЯ-1» — the pack goes to the defect shelf, not down the line.
            if (feedback.result.event.stage === 'tested_defect') {
                return { tone: 'refused', text: feedback.result.message };
            }
            // Credited or not, the pack went through — the sound's rule.
            return { tone: 'accepted', text: null };
        case 'refusal':
            return { tone: 'refused', text: feedback.message };
        case 'diagnostic':
            return { tone: 'neutral', text: null };
        case 'defect':
            return { tone: 'refused', text: feedback.result.message };
    }
}

/** One of the day's figures under the scan view: small, tabular, never a card. */
export interface StationCounter {
    label: string;
    value: number;
}

interface LastScanFeedbackProps {
    feedback: StationFeedback | null;
    lastScan: ScanEvent | null;
    /** The scanner's own word about the last burst («СК-6»). */
    notice?: ScannerNotice | null | undefined;
    /** The day's figures for this table, drawn small under the tile. */
    counters?: readonly StationCounter[] | undefined;
    /** Drawn in the tile's place — the testing bench's pack under test. */
    lead?: ReactNode;
    /**
     * Drawn instead of the whole scan view while nothing has happened in this
     * session — the free table's login code («СК-17»). The first scan, burst
     * or pack under test replaces it.
     */
    idle?: ReactNode;
    /** The work table this screen is, which names a defect found here («КЯ-10»). */
    foundAt?: FloorDefectKind | undefined;
    /** The table's stage: the scanned pack's model opens in its view («Р-25g-c»). */
    stage?: StationKind | null | undefined;
    /**
     * «Р-27r»: who sits at the table now (`sittingKey`). When it changes, the
     * pack kept under a refusal and the scanner's word about the last burst
     * belonged to the previous person, and leave with them.
     */
    sitting?: string | undefined;
}

function shortText(length: number): string {
    const word = plural(length, 'символ', 'символи', 'символів');
    return `Код закороткий: ${length} ${word}, не 10 - відскануйте етикетку ще раз`;
}

/**
 * What the strip above the tile says when the scan just read is not the answer
 * on it: red for a refusal or a broken burst, amber for a scan kept on this
 * device («СК-20»).
 */
type StripLook = 'refused' | 'queued' | 'neutral';

interface Strip {
    text: string;
    read: { serial: string; at: number } | null;
    look: StripLook;
    /** «ПГ-5b»: the guide's card about this sentence, for «Що робити?» beside it. */
    help: GuideCardRef | null;
}

/** A server's refusal the guide has a card for; none for a sentence it does not quote. */
function helpForSentence(text: string): GuideCardRef | null {
    return cardForSentence(text);
}

function refusalOf(feedback: StationFeedback | null, notice: ScannerNotice | null): Strip | null {
    if (notice?.kind === 'short') {
        return {
            text: shortText(notice.length),
            read: null,
            look: 'refused',
            help: guideCard('scanner-short-code'),
        };
    }
    if (notice?.kind === 'no-enter') {
        return {
            text: noEnterScanText(notice.text),
            read: null,
            look: 'refused',
            help: guideCard('scanner-no-enter'),
        };
    }
    if (feedback?.kind === 'refusal' || feedback?.kind === 'diagnostic') {
        return {
            text: feedback.message,
            read: { serial: feedback.serial, at: feedback.at },
            look: feedback.kind === 'refusal' ? 'refused' : 'neutral',
            help: feedback.kind === 'refusal' ? helpForSentence(feedback.message) : null,
        };
    }
    if (feedback?.kind === 'queued') {
        const { waiting } = feedback;
        let text = QUEUED_TEXT;
        let help: GuideCardRef | null = guideCard('work-offline');
        if (waiting) {
            text = waiting.stuck ? CHAIN_STUCK_TEXT : chainWaitText(waiting.attempts);
            // A wait for the stage before is not a lost connection.
            help = waiting.stuck ? guideCard('work-stage-missing') : null;
        }
        return { text, read: { serial: feedback.serial, at: feedback.at }, look: 'queued', help };
    }
    return null;
}

/**
 * The strip's look: red for a refusal, amber for a scan kept on the device,
 * the raised surface for the printer's test label («Р-27p»).
 */
const STRIP_LOOK: Record<StripLook, string> = {
    refused: 'border-danger bg-danger/10 text-ink',
    queued: 'border-warning bg-warning/10 text-warning',
    neutral: 'border-line-strong bg-surface-raised text-ink',
};

const STRIP = 'rounded-md px-[2vmin] py-[1vmin] text-st-body font-semibold';
const STRIP_WARNING = `${STRIP} bg-warning/10 text-warning`;
const STRIP_DANGER = `${STRIP} bg-danger/10 text-danger`;
const STRIP_SUCCESS = `${STRIP} bg-success/10 text-success`;

/**
 * The answer to the last scan: the tile, the strips under it, the day's
 * figures, and the article's picture beside them.
 *
 * Since «СК-17» (29.10.2026, the owner: one screen, the battery in colour)
 * the answer is a tile (`ScanTile`): the article on its own colour, the
 * serial under it the largest figure on the screen. The serial still takes
 * the answer's tone for a second and returns to ink; the sentence under it
 * keeps its tone until the next scan. A refusal — the server's, a short burst,
 * a burst without Enter — is a red strip above the tile, and the tile under
 * it is the scan before, dimmed: the last good pack stays on screen, and
 * nobody can take it for the answer to the scan just read. The verdict
 * strips (a defect written, another article than before, the warehouse, the
 * first pack of a run, a slow scanner) stand under the tile in a box of their
 * own that scrolls, so the page never does.
 *
 * Since «У-4» (02.10.2026) an accepted scan also draws the article it was —
 * the model, else the photo — with «Перевірте: той самий виріб?»: a run is one
 * article, so the picture after pack N is the reference for pack N + 1. Since
 * «СК-17» it sits beside the tile, at most two fifths of the width, contained
 * in the column's height rather than setting it.
 *
 * Since «СК-6» (05.10.2026) the scanner has a word of its own here, and since
 * «СК-12» (28.10.2026) a burst of a label's length that never got its Enter
 * stands first the same way: the scanner beeped, nothing was sent. Each stays
 * until the next scan.
 *
 * Since «СК-1» (05.10.2026) every answer is also heard: the accepting tone on
 * a recorded scan — credited or not, the pack went through — and the refusing
 * one on a refusal, a short burst and a burst without Enter, so a person whose
 * eyes are on the pack knows without turning to the screen. A slow burst plays
 * nothing of its own: it arrives with the scan's answer, which already has its
 * tone.
 *
 * Since «СК-14» (28.10.2026) every answer and every refusing burst is also
 * seen from the side: the card hands what it was given to the station's
 * whole-screen flash (`ScanFlash`) — green for a recorded scan, red with the
 * sentence for a refusal, a defect written (at a work table, and since
 * «ВТК-1» at the testing bench), a short burst and a burst without Enter. The card is the one place that receives every answer, so
 * the flash answers the very object the card shows and the sound plays for.
 */
/** An answer that recorded something: the tile draws it. */
function recorded(
    feedback: StationFeedback,
): feedback is Extract<StationFeedback, { kind: 'result' | 'unattributed' | 'defect' }> {
    return (
        feedback.kind === 'result' || feedback.kind === 'unattributed' || feedback.kind === 'defect'
    );
}

export default function LastScanFeedback({
    feedback,
    lastScan,
    notice: heardNotice = null,
    counters = [],
    lead,
    idle,
    foundAt,
    stage = null,
    sitting = '',
}: LastScanFeedbackProps) {
    const [fadedAt, setFadedAt] = useState<number | null>(null);
    // «Р-27r»: a burst read before the occupant changed is not this person's.
    const notice = useSinceSitting(sitting, heardNotice);
    const flash = useScanFlash();
    // «Р-27s»: the column the answer stands in; when it is shorter than the
    // answer, the name shortens to the surname and the article to one line.
    const answerBox = useRef<HTMLElement>(null);
    const giveWay = useTightBox(answerBox);
    // The last answer that recorded something, kept across a refusal so the
    // tile under the red strip is the pack before it. Adjusted while
    // rendering, React's own pattern for state that follows a prop.
    const [seen, setSeen] = useState<StationFeedback | null>(feedback);
    const [kept, setKept] = useState<StationFeedback | null>(
        feedback && recorded(feedback) ? feedback : null,
    );
    if (feedback !== seen) {
        setSeen(feedback);
        if (feedback && recorded(feedback)) setKept(feedback);
    }
    useSittingReset(sitting, () => setKept(null));

    useEffect(() => {
        if (!feedback) return;
        const timer = setTimeout(() => setFadedAt(feedback.at), HOLD_MS);
        return () => clearTimeout(timer);
    }, [feedback]);

    // Each answer and each burst is a new object, so the same refusal twice in
    // a row is heard twice — as it is shown twice. Keyed on `at`: the outbox
    // re-draws a waiting scan's line every minute («СК-20»), and that is not
    // a new answer to hear. A scan kept on the device beeps as accepted — the
    // person must not stop. «СК-14»: the same object flashes the whole screen.
    const heardAt = useRef<number | null>(null);
    useEffect(() => {
        if (!feedback || heardAt.current === feedback.at) return;
        heardAt.current = feedback.at;
        playScanSound(feedback.kind === 'refusal' ? 'refused' : 'accepted');
        const cue = cueOf(feedback);
        if (cue) flash(cue);
    }, [feedback, flash]);

    useEffect(() => {
        if (notice?.kind === 'short' || notice?.kind === 'no-enter') playScanSound('refused');
    }, [notice]);

    useEffect(() => {
        if (notice?.kind === 'short') flash({ tone: 'refused', text: shortText(notice.length) });
        if (notice?.kind === 'no-enter') {
            flash({ tone: 'refused', text: noEnterScanText(notice.text) });
        }
    }, [notice, flash]);

    if (idle && feedback === null && notice === null && !lead) return <>{idle}</>;

    const refusal = refusalOf(feedback, notice);
    // The test label's strip is no refusal: the pack before it stays bright.
    const dims = refusal !== null && refusal.look !== 'neutral';
    // The tile is the answer itself, or — under a refusal or a scan kept on
    // the device — the pack before it.
    const tileSource = feedback && recorded(feedback) ? feedback : kept;
    const shown = shownOf(tileSource, lastScan, foundAt);
    const held = refusal === null && feedback !== null && fadedAt !== feedback.at;
    const accepted =
        feedback?.kind === 'result' || feedback?.kind === 'unattributed' ? feedback : null;
    const pictured =
        tileSource?.kind === 'result' || tileSource?.kind === 'unattributed' ? tileSource : null;
    const card = pictured?.result.battery ?? null;
    const defect = feedback?.kind === 'defect' ? feedback.result : null;
    const tileColor = tileSource && recorded(tileSource) ? tileSource.result.battery?.color : null;

    return (
        <div
            className={`grid h-full min-h-0 gap-[2vmin] overflow-hidden ${
                card
                    ? 'grid-cols-[minmax(0,3fr)_minmax(0,2fr)] portrait:grid-cols-1 portrait:grid-rows-[auto_minmax(0,1fr)]'
                    : 'grid-cols-1'
            }`}
        >
            <div className="flex min-h-0 min-w-0 flex-col gap-[1.5vmin]">
                {/* «Р-27s» (P-176 D8): the rows of the answer each keep their
                    own place. The column clips at its own edge, so a row that
                    still does not fit after the name and the article gave way
                    is cut here — never drawn over the run's line below, which
                    is what the owner photographed on 28.11.2026. */}
                <section
                    ref={answerBox}
                    role="status"
                    aria-atomic="true"
                    data-give-way={giveWay || undefined}
                    className="flex min-h-0 flex-1 flex-col gap-[1.2vmin] overflow-hidden"
                >
                    <span className="overline">Останнє сканування</span>
                    {/* «Р-27p» (P-163 D3): the centred card of `ScanFlash`
                        leaves after eight seconds or a touch, so the refusal
                        is drawn here as well, in its red look with the time,
                        until the next scan — and it wraps, never clips. A
                        scan kept on the device keeps its yellow strip, the
                        printer's test label a neutral one. */}
                    {refusal && (
                        <div
                            data-testid="refusal-text"
                            data-look={refusal.look}
                            className={`shrink-0 rounded-md border-2 px-[2vmin] py-[1.2vmin] ${STRIP_LOOK[refusal.look]}`}
                        >
                            <div className="flex items-start justify-between gap-[2vmin]">
                                <p className="text-st-header font-semibold">{refusal.text}</p>
                                {refusal.help && <WhatToDo card={refusal.help} />}
                            </div>
                            {refusal.read && (
                                <p className="text-st-body">
                                    {'Прочитано: '}
                                    <span className="font-semibold tnum">
                                        {serialForPeople(refusal.read.serial)}
                                    </span>
                                    <span className="tnum">{` · ${timeOf(refusal.read.at)}`}</span>
                                </p>
                            )}
                        </div>
                    )}
                    {lead ??
                        (shown ? (
                            <ScanTile
                                article={shown.article}
                                color={tileColor}
                                serial={shown.serial}
                                serialTone={held ? TONE_TEXT[shown.tone] : TONE_TEXT.idle}
                                verdict={shown.verdict}
                                time={shown.time}
                                dateTime={shown.dateTime}
                                message={(giveWay > 0 && shown.shortMessage) || shown.message}
                                messageTone={TONE_TEXT[shown.tone]}
                                dimmed={dims}
                                tight={giveWay > 1}
                            />
                        ) : (
                            !refusal && (
                                <p className="shrink-0 rounded-lg border border-line bg-surface px-[2.5vmin] py-[3vmin] text-st-header text-ink-muted">
                                    Відскануйте етикетку виробу. Номер з'явиться тут.
                                </p>
                            )
                        ))}
                    <div className={`flex flex-col gap-[1vmin] ${STATION_SCROLL}`}>
                        {/* «КЯ-1»: the server's own sentence, «Брак записано: …»,
                            and the warning after it when nobody holds the
                            table. */}
                        {defect && <p className={STRIP_DANGER}>{defect.message}</p>}
                        {/* «СК-20»: a scan the outbox delivered, with its two times. */}
                        {accepted?.delivered && (
                            <p className={STRIP_SUCCESS}>
                                {deliveredText(accepted.result, accepted.delivered.sentAt)}
                            </p>
                        )}
                        <OutboxList />
                        {notice?.kind === 'slow' && (
                            <p className={STRIP_WARNING}>
                                Сканер повільний - перевірте кабель або USB-хаб
                            </p>
                        )}
                        {accepted?.changedFrom && (
                            <p className={STRIP_WARNING}>
                                {`Інший виріб, ніж попередній: було ${accepted.changedFrom}, зараз ${accepted.result.unit.battery_name}`}
                            </p>
                        )}
                        {/* «У-7»: the pack took what the shelf had; the rest
                            is the warehouse book being wrong, said where
                            somebody can go and look. */}
                        {accepted && accepted.result.stock_shortage.length > 0 && (
                            <div className={STRIP_WARNING}>
                                <p>Склад не віддав усього:</p>
                                {accepted.result.stock_shortage.map((line) => (
                                    <p key={line} className="font-normal">
                                        {line}
                                    </p>
                                ))}
                            </div>
                        )}
                        {accepted?.firstOfRun && (
                            <p className={`${STRIP} bg-accent/10 text-ink`}>
                                Перший виріб партії: звірте з моделлю
                            </p>
                        )}
                    </div>
                </section>
                {counters.length > 0 && (
                    <dl className="flex shrink-0 flex-wrap gap-x-[3vmin] gap-y-[0.5vmin] text-st-body">
                        {counters.map((counter) => (
                            <div key={counter.label} className="flex items-baseline gap-[1vmin]">
                                <dt className="text-ink-muted">{counter.label}</dt>
                                <dd className="font-semibold tnum text-ink">{counter.value}</dd>
                            </div>
                        ))}
                    </dl>
                )}
            </div>

            {pictured && card && (
                <div
                    className={`flex min-h-0 min-w-0 flex-col gap-[1vmin] overflow-hidden transition-opacity ${dims ? 'opacity-40' : ''}`}
                >
                    <div className="min-h-0 w-full min-w-0 flex-1" data-testid="scan-preview">
                        <BatteryPreview
                            batteryId={card.id}
                            name={card.name}
                            media={card.media}
                            fill
                            closeOn={feedback}
                            stage={stage}
                        />
                    </div>
                    {!dims && (
                        <div className="flex shrink-0 flex-col gap-[0.5vmin] text-st-body">
                            <p className="text-ink">
                                {pictured.result.event.stage === 'assembled'
                                    ? `Присвоєно ${serialForPeople(pictured.result.unit.serial)}`
                                    : `${serialForPeople(pictured.result.unit.serial)} - ${eventStageLabel(pictured.result.event.stage)}`}
                            </p>
                            <p className="font-semibold text-ink">Перевірте: той самий виріб?</p>
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}
