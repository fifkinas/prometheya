import { useEffect, useState } from 'react';

import type { ScanEvent, ScanResult } from '@/api/production.api';
import { Card } from '@/components/ui';
import { plural } from '@/lib/plural';
import { eventStageLabel } from '@/features/production/stageLabels';
import BatteryPreview from './BatteryPreview';
import { useScanFlash, type ScanFlashCue } from './scanFlashCue';
import { playScanSound } from './scanSound';
import { noEnterScanText } from './stationErrors';
import { FEEDBACK_SERIAL, TONE_TEXT, type FeedbackTone } from './stationStyles';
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
      }
    | { kind: 'refusal'; serial: string; message: string; at: number }
    /** «КЯ-1»: «Брак» pressed at this table and written. */
    | { kind: 'defect'; result: ScanResult; at: number };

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
    tone: FeedbackTone;
}

function shownOf(feedback: StationFeedback | null, lastScan: ScanEvent | null): Shown | null {
    if (feedback?.kind === 'result') {
        const { unit, event, credited, message } = feedback.result;
        return {
            serial: unit.serial,
            article: unit.battery_name,
            verdict: eventStageLabel(event.stage),
            time: timeOf(event.scanned_at),
            dateTime: event.scanned_at,
            // The server's own sentence, verbatim: «Зараховано: …» or the
            // warning that nobody holds the table.
            message,
            tone: credited ? 'credited' : 'unbound',
        };
    }
    if (feedback?.kind === 'defect') {
        const { unit, event } = feedback.result;
        return {
            serial: unit.serial,
            article: unit.battery_name,
            verdict: eventStageLabel(event.stage),
            time: timeOf(event.scanned_at),
            dateTime: event.scanned_at,
            // The sentence is the band below, which stays until the next
            // scan: the pack has to reach the defect shelf, not a green tick.
            message: null,
            tone: 'idle',
        };
    }
    if (feedback?.kind === 'refusal') {
        return {
            serial: feedback.serial,
            article: null,
            verdict: null,
            // Nothing was recorded, so there is no server time to show; the
            // moment of the attempt is what the worker is looking for.
            time: timeOf(feedback.at),
            dateTime: null,
            message: feedback.message,
            tone: 'refused',
        };
    }
    // After a reload the session has heard nothing yet; the table's last
    // recorded event stands in, named plainly and without a colour, since it
    // is history rather than an answer to anything just done.
    if (lastScan) {
        return {
            serial: lastScan.serial,
            article: lastScan.battery_name,
            verdict: eventStageLabel(lastScan.stage),
            time: timeOf(lastScan.scanned_at),
            dateTime: lastScan.scanned_at,
            message: lastScan.worker_name,
            tone: 'idle',
        };
    }
    return null;
}

/** What the whole screen flashes for an answer («СК-14»): the card's own tone, in two colours. */
function cueOf(feedback: StationFeedback): ScanFlashCue {
    switch (feedback.kind) {
        case 'result':
            // Credited or not, the pack went through — the sound's rule.
            return { tone: 'accepted', text: null };
        case 'refusal':
            return { tone: 'refused', text: feedback.message };
        case 'defect':
            return { tone: 'refused', text: feedback.result.message };
    }
}

interface LastScanFeedbackProps {
    feedback: StationFeedback | null;
    lastScan: ScanEvent | null;
    /** The scanner's own word about the last burst («СК-6»). */
    notice?: ScannerNotice | null | undefined;
}

function shortText(length: number): string {
    const word = plural(length, 'символ', 'символи', 'символів');
    return `Код закороткий: ${length} ${word}, не 10 — відскануйте етикетку ще раз`;
}

/**
 * The answer to the last scan: serial, article, verdict, time.
 *
 * The colour goes on the figure and never on a filled tile. A tile that turns
 * green and red is a traffic light, and the one thing it cannot do is hold the
 * serial large enough to be compared with a label. The colour holds for a
 * second and the figure returns to ink; the sentence under it keeps its tone
 * until the next scan replaces it.
 *
 * Since «У-4» (02.10.2026) an accepted scan also draws the article it was —
 * the model, else the photo — with «Перевірте: той самий виріб?»: a run is one
 * article, so the picture after pack N is the reference for pack N + 1. When
 * the article differs from the scan before, a band says which two, and it
 * stays until the next scan. Since «У-4c» (24.10.2026, the owner's «b» on
 * «В-38»: a bigger model in place, no separate window) the model fills the
 * card's width and the serial and the phrase sit under it.
 *
 * Since «СК-6» (05.10.2026) the scanner has a word of its own here. A burst
 * of two to five characters is a scanner that lost part of a label, and the
 * band that says so stands first, because the serial under it is the scan
 * before; a burst with a pause over 120 ms is accepted and named slow under
 * the server's sentence, because the pack went through and the cable or the
 * hub is what needs a look. Since «СК-12» (28.10.2026) a burst of a label's
 * length that never got its Enter stands first the same way: the scanner beeped,
 * nothing was sent, and before this the screen did not change at all. Each
 * stays until the next scan.
 *
 * Since «СК-1» (05.10.2026) every answer is also heard: the accepting tone on
 * a recorded scan — credited or not, the pack went through — and the refusing
 * one on a refusal, a short burst and a burst without Enter, so a person whose eyes are on the
 * pack knows without turning to the screen. A slow burst plays nothing of its
 * own: it arrives with the scan's answer, which already has its tone.
 *
 * Since «СК-14» (28.10.2026) every answer and every refusing burst is also
 * seen from the side: the card hands what it was given to the station's
 * whole-screen flash (`ScanFlash`) — green for a recorded scan, red with the
 * sentence for a refusal, a defect written, a short burst and a burst
 * without Enter. The card is the one place that receives every answer, so
 * the flash answers the very object the card shows and the sound plays for.
 */
export default function LastScanFeedback({
    feedback,
    lastScan,
    notice = null,
}: LastScanFeedbackProps) {
    const [fadedAt, setFadedAt] = useState<number | null>(null);
    const flash = useScanFlash();

    useEffect(() => {
        if (!feedback) return;
        const timer = setTimeout(() => setFadedAt(feedback.at), HOLD_MS);
        return () => clearTimeout(timer);
    }, [feedback]);

    // Each answer and each burst is a new object, so the same refusal twice in
    // a row is heard twice — as it is shown twice.
    useEffect(() => {
        if (feedback) playScanSound(feedback.kind === 'refusal' ? 'refused' : 'accepted');
    }, [feedback]);

    useEffect(() => {
        if (notice?.kind === 'short' || notice?.kind === 'no-enter') playScanSound('refused');
    }, [notice]);

    // «СК-14»: the same objects again, for the whole screen.
    useEffect(() => {
        if (feedback) flash(cueOf(feedback));
    }, [feedback, flash]);

    useEffect(() => {
        if (notice?.kind === 'short') flash({ tone: 'refused', text: shortText(notice.length) });
        if (notice?.kind === 'no-enter') {
            flash({ tone: 'refused', text: noEnterScanText(notice.text) });
        }
    }, [notice, flash]);

    const shown = shownOf(feedback, lastScan);
    const held = feedback !== null && fadedAt !== feedback.at;
    const accepted = feedback?.kind === 'result' ? feedback : null;
    const card = accepted?.result.battery ?? null;
    const defect = feedback?.kind === 'defect' ? feedback.result : null;

    return (
        <Card padding="lg" className="flex flex-col gap-3">
            <section role="status" aria-atomic="true" className="flex flex-col gap-3">
                <span className="overline">Останнє сканування</span>
                {notice?.kind === 'short' && (
                    <p className="rounded-2xl bg-danger/10 px-4 py-3 text-xl font-semibold text-danger">
                        {shortText(notice.length)}
                    </p>
                )}
                {notice?.kind === 'no-enter' && (
                    <p className="rounded-2xl bg-danger/10 px-4 py-3 text-xl font-semibold text-danger">
                        {noEnterScanText(notice.text)}
                    </p>
                )}
                {shown ? (
                    <>
                        <span
                            className={`${FEEDBACK_SERIAL} ${held ? TONE_TEXT[shown.tone] : TONE_TEXT.idle}`}
                        >
                            {shown.serial}
                        </span>
                        <div className="flex flex-wrap items-baseline gap-x-6 gap-y-1 text-2xl">
                            {shown.article && (
                                <span className="font-semibold text-ink">{shown.article}</span>
                            )}
                            {shown.verdict && (
                                <span className="text-ink-muted">{shown.verdict}</span>
                            )}
                            {shown.time &&
                                (shown.dateTime ? (
                                    <time
                                        dateTime={shown.dateTime}
                                        className="tnum text-ink-subtle"
                                    >
                                        {shown.time}
                                    </time>
                                ) : (
                                    <span className="tnum text-ink-subtle">{shown.time}</span>
                                ))}
                        </div>
                        {shown.message && (
                            <p className={`text-2xl font-semibold ${TONE_TEXT[shown.tone]}`}>
                                {shown.message}
                            </p>
                        )}
                        {/* «КЯ-1»: the server's own sentence, «Брак записано: …»,
                            and the warning after it when nobody holds the
                            table. */}
                        {defect && (
                            <p className="rounded-2xl bg-danger/10 px-4 py-3 text-xl font-semibold text-danger">
                                {defect.message}
                            </p>
                        )}
                        {notice?.kind === 'slow' && (
                            <p className="rounded-2xl bg-warning/10 px-4 py-3 text-xl font-semibold text-warning">
                                Сканер повільний — перевірте кабель або USB-хаб
                            </p>
                        )}
                        {accepted?.changedFrom && (
                            <p className="rounded-2xl bg-warning/10 px-4 py-3 text-xl font-semibold text-warning">
                                {`Інший виріб, ніж попередній: було ${accepted.changedFrom}, зараз ${accepted.result.unit.battery_name}`}
                            </p>
                        )}
                        {/* «У-7»: the pack took what the shelf had; the rest
                            is the warehouse book being wrong, said where
                            somebody can go and look. */}
                        {accepted && accepted.result.stock_shortage.length > 0 && (
                            <div className="rounded-2xl bg-warning/10 px-4 py-3 text-lg text-warning">
                                <p className="font-semibold">Склад не віддав усього:</p>
                                {accepted.result.stock_shortage.map((line) => (
                                    <p key={line}>{line}</p>
                                ))}
                            </div>
                        )}
                        {accepted?.firstOfRun && (
                            <p className="rounded-2xl bg-accent/10 px-4 py-3 text-xl font-semibold text-ink">
                                Перший виріб партії: звірте з моделлю
                            </p>
                        )}
                    </>
                ) : (
                    <p className="text-2xl text-ink-muted">
                        Відскануйте етикетку виробу. Номер з'явиться тут.
                    </p>
                )}
            </section>

            {accepted && card && (
                <div className="flex flex-col gap-3">
                    <div className="w-full min-w-0" data-testid="scan-preview">
                        <BatteryPreview
                            batteryId={card.id}
                            name={card.name}
                            media={card.media}
                            wide
                        />
                    </div>
                    <div className="flex flex-col gap-2 text-xl">
                        <p className="text-ink">
                            {accepted.result.event.stage === 'assembled'
                                ? `Присвоєно № ${accepted.result.unit.serial}`
                                : `№ ${accepted.result.unit.serial} — ${eventStageLabel(accepted.result.event.stage)}`}
                        </p>
                        <p className="font-semibold text-ink">Перевірте: той самий виріб?</p>
                    </div>
                </div>
            )}
        </Card>
    );
}
