import type { ReactNode } from 'react';

import type { StationView } from '@/api/production.api';
import { printerLine } from '@/features/production/printerLine';
import { useStationHelp } from '@/features/guide/stationHelp';
import { WhatToDo } from '@/features/guide/WhatToDo';

import { printerHelp } from '../printerHelp';
import { OutboxWarnLine } from '../OutboxList';
import { OUTBOX_WARN_AT } from '../scanOutbox';
import { breakText } from '../stationDayText';
import { useChrome } from '../stationChrome';
import { signedInText } from '../stationLogin';
import { DeskButton } from './DeskButton';
import { hm } from './deskText';

interface StationDeskProps {
    view: StationView;
    /** What the body shows now (`deskBody`), already drawn by the assembly station. */
    body: ReactNode;
    /**
     * Today's scan card (`LastScanFeedback`): always mounted, because its
     * tone and flash are its effects, and seen only while it is the body.
     */
    feedback: ReactNode;
    feedbackShown: boolean;
    /** The person column (`DeskPerson`). */
    person: ReactNode;
    /** In place of the table's name and the break: the products' way back and title (04). */
    lead?: ReactNode;
}

/**
 * «Р-27w-1» (P-217 W1, W4): the assembly table's frame while somebody holds
 * it, on a screen lying on its side. Two columns: the work on the left
 * (the header, a notice line while one exists, the body) and the person on
 * the right, a hairline between them. Every list in it counts its rows from
 * the height it was given; nothing in the frame scrolls.
 *
 * The frame's behaviour (the badge, the beat, the windows) is the screen's
 * (`StationChromeContext`), so the desk and today's header share one of each.
 */
export default function StationDesk({
    view,
    body,
    feedback,
    feedbackShown,
    person,
    lead = null,
}: StationDeskProps) {
    return (
        <div
            data-station-desk=""
            data-testid="station-desk"
            className="station-desk row-start-1 grid min-h-0 min-w-0 grid-cols-[minmax(0,1fr)_1px_var(--spacing-dk-col)] gap-x-[3vmin]"
        >
            <section aria-label="Робота" className="flex min-h-0 min-w-0 flex-col">
                <DeskHeader view={view} lead={lead} />
                <DeskNotice view={view} />
                <div className="flex min-h-0 flex-1 flex-col pt-[1.66vmin]">
                    <div
                        data-refusal-hold=""
                        className={feedbackShown ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}
                    >
                        {feedback}
                    </div>
                    {!feedbackShown && body}
                </div>
            </section>
            <div aria-hidden="true" className="bg-line" />
            {person}
        </div>
    );
}

/** W4: the table, the break, «Інструкції». No edge tab on the desk: its toggle is here. */
function DeskHeader({ view, lead }: { view: StationView; lead: ReactNode }) {
    const help = useStationHelp();
    return (
        <header className="flex h-dk-target shrink-0 items-center gap-[2.66vmin]">
            <h1
                className={
                    lead
                        ? 'sr-only'
                        : 'min-w-0 truncate text-dk-head font-semibold tracking-tight text-ink'
                }
            >
                {view.workplace.label_uk}
            </h1>
            {lead ?? (
                <span data-testid="station-break" className="shrink-0 text-dk-body text-ink-muted">
                    {breakText(view.next_break)}
                </span>
            )}
            <span className="flex-1" />
            {help && (
                <DeskButton
                    size="small"
                    data-help-toggle=""
                    aria-expanded={help.open}
                    aria-controls="station-instructions"
                    onClick={() => help.setOpen(!help.open)}
                >
                    Інструкції
                </DeskButton>
            )}
        </header>
    );
}

/**
 * W4: one line under the header, only while there is something to say, the
 * first that holds: the badge's release window, the badge's refusal, a phone
 * that just signed in, the sticker's word about moving this PC, a printer
 * that will not print (with «Що робити?»), the server's silence with the
 * scans this device holds. «СК-56»: a queue of 500 held scans or more comes
 * after the sticker's word, before the printer, and stays while it lasts.
 */
function DeskNotice({ view }: { view: StationView }) {
    const chrome = useChrome();
    if (!chrome) return null;
    const { badge, loginQr, outbox, homing, isError } = chrome;
    const printer = view.printer;
    let line: ReactNode = null;

    if (badge.release) {
        line = (
            <div role="status" className="flex min-w-0 flex-1 items-center gap-[2vmin]">
                <p className="min-w-0 truncate font-semibold text-warning">{badge.release.text}</p>
                <DeskButton size="small" onClick={badge.cancelRelease}>
                    Не звільняти
                </DeskButton>
            </div>
        );
    } else if (badge.notice) {
        line = (
            <p role="alert" className="min-w-0 truncate font-semibold text-danger">
                {badge.notice}
            </p>
        );
    } else if (loginQr?.signedIn) {
        line = (
            <p role="status" className="min-w-0 truncate font-semibold text-success">
                {signedInText(loginQr.signedIn.name, loginQr.signedIn.seated)}
            </p>
        );
    } else if (homing) {
        line = homing;
    } else if (outbox.rows.length >= OUTBOX_WARN_AT) {
        line = <OutboxWarnLine held={outbox.rows.length} serverDown={outbox.downSince !== null} />;
    } else if (printer && printer.state !== 'ok') {
        line = (
            <div className="flex min-w-0 flex-1 items-center gap-[2vmin]">
                <p
                    data-testid="printer-strip"
                    data-printer-folded=""
                    className="line-clamp-2 min-w-0 flex-1 font-semibold text-warning"
                >
                    {printer.folded ?? printer.short ?? printerLine(printer)}
                </p>
                <WhatToDo card={printerHelp(printer)} />
            </div>
        );
    } else if (outbox.downSince !== null || isError) {
        line = (
            <p role="status" className="min-w-0 truncate font-semibold text-danger">
                {outbox.downSince !== null
                    ? `Сервер недоступний з ${hm(new Date(outbox.downSince).toISOString())}`
                    : "Немає зв'язку"}
                {outbox.rows.length > 0 && (
                    <span className="ml-[2vmin] text-warning tnum">{`Черга: ${outbox.rows.length}`}</span>
                )}
            </p>
        );
    } else if (outbox.rows.length > 0) {
        line = (
            <p role="status" className="min-w-0 truncate font-semibold text-warning tnum">
                {`Черга: ${outbox.rows.length}`}
            </p>
        );
    }

    if (line === null) return null;
    return (
        <div
            data-testid="desk-notice"
            className="flex min-h-dk-target shrink-0 items-center border-y border-line text-dk-body"
        >
            {line}
        </div>
    );
}
