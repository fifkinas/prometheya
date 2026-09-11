import { useEffect, useState } from 'react';

import type { ScanEvent, ScanResult } from '@/api/production.api';
import { Card } from '@/components/ui';
import { eventStageLabel } from '@/features/production/stageLabels';
import { FEEDBACK_SERIAL, TONE_TEXT, type FeedbackTone } from './stationStyles';

/**
 * What the station last heard back, in this session.
 *
 * `at` is when it arrived here, and it is what restarts the colour hold: the
 * same serial refused twice in a row is two events on the screen, not one.
 */
export type StationFeedback =
    | { kind: 'result'; result: ScanResult; at: number }
    | { kind: 'refusal'; serial: string; message: string; at: number };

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

interface LastScanFeedbackProps {
    feedback: StationFeedback | null;
    lastScan: ScanEvent | null;
}

/**
 * The answer to the last scan: serial, article, verdict, time.
 *
 * The colour goes on the figure and never on a filled tile. A tile that turns
 * green and red is a traffic light, and the one thing it cannot do is hold the
 * serial large enough to be compared with a label. The colour holds for a
 * second and the figure returns to ink; the sentence under it keeps its tone
 * until the next scan replaces it.
 */
export default function LastScanFeedback({ feedback, lastScan }: LastScanFeedbackProps) {
    const [fadedAt, setFadedAt] = useState<number | null>(null);

    useEffect(() => {
        if (!feedback) return;
        const timer = setTimeout(() => setFadedAt(feedback.at), HOLD_MS);
        return () => clearTimeout(timer);
    }, [feedback]);

    const shown = shownOf(feedback, lastScan);
    const held = feedback !== null && fadedAt !== feedback.at;

    return (
        <Card padding="lg" className="flex flex-col gap-3">
            <section role="status" aria-atomic="true" className="flex flex-col gap-3">
                <span className="overline">Останнє сканування</span>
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
                    </>
                ) : (
                    <p className="text-2xl text-ink-muted">
                        Відскануйте етикетку виробу. Номер з'явиться тут.
                    </p>
                )}
            </section>
        </Card>
    );
}
