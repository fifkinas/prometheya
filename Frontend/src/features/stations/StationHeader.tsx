import { useEffect, useState, type ReactNode } from 'react';

import type { StationView, TablePlan, TablePrinter } from '@/api/production.api';
import { Avatar, Modal } from '@/components/ui';
import { WHERE_THE_TABLE_PASSWORD_IS_SET } from '@/features/auth/signInWords';
import { printerLine } from '@/features/production/printerLine';
import { stationKindLabel } from '@/features/production/stageLabels';
import { guideCard, type GuideCardRef } from '@/features/guide/guide';
import { WhatToDo } from '@/features/guide/WhatToDo';
import { StationLoginModal } from '@/features/workplace/StationLoginModal';
import { StationOccupiedModal } from '@/features/workplace/StationOccupiedModal';
import type { StationLoginQr } from '@/hooks/useStationLoginQr';

import { StationButton } from './StationButton';
import { breakText, lastPrintText } from './stationDayText';
import { StationCabinet } from './StationCabinet';
import { kioskIdText } from './kioskIdentity';
import StationLoginQrCard from './StationLoginQrCard';
import { signedInText } from './stationLogin';
import { STATION_TOP } from './stationStyles';
import { useBadgeSeat } from './useBadgeSeat';
import { useOutbox } from './useOutbox';
import { stationBeatKind, useStationBeat } from './useStationBeat';

interface StationHeaderProps {
    code: string;
    view: StationView;
    /** The station's `/ws` channel holds its topic (opened by StationApp, «СК-9a»). */
    isLive: boolean;
    /** State of the station query itself, for the badge: a failed poll is «Немає зв'язку». */
    isError: boolean;
    updatedAt: number | undefined;
    /** The phone-login code, drawn in the «QR входу» window («СК-17»). */
    loginQr?: StationLoginQr | undefined;
    /** The free table's work area is the code itself, so the window is not offered. */
    qrTileShown?: boolean | undefined;
    /** The sticker's word about moving this PC («О-4»): the strip row's when present. */
    homing?: ReactNode;
}

/** «Сьогодні за цим столом: …» in one line, with the shift lead's note after it. */
function planText(plan: TablePlan): string | null {
    const who =
        plan.people.length > 0
            ? `Сьогодні за цим столом: ${plan.people.map((p) => p.full_name).join(', ')}`
            : plan.posts.length > 0
              ? `Сьогодні цей стіл — для: ${plan.posts.join(', ')}`
              : null;
    if (!who) return plan.note;
    return plan.note ? `${who}. ${plan.note}` : who;
}

/** One coloured dot and, when something is wrong, the word for it. */
function Dot({ tone }: { tone: 'ok' | 'warn' | 'bad' | 'idle' }) {
    const fill = {
        ok: 'bg-success',
        warn: 'bg-warning',
        bad: 'bg-danger',
        idle: 'bg-line-strong',
    }[tone];
    return <span aria-hidden="true" className={`size-3 shrink-0 rounded-full ${fill}`} />;
}

function hmOf(at: number): string {
    return new Date(at).toLocaleTimeString('uk-UA', {
        timeZone: 'Europe/Kyiv',
        hour: '2-digit',
        minute: '2-digit',
    });
}

// Upright the row may grow: the printer's line with what to do is three or four
// lines in what «Що робити?» and the break leave of 800 px, and there is height.
const STRIP_ROW =
    'flex h-[clamp(44px,6vmin,64px)] portrait:h-auto portrait:min-h-[clamp(44px,6vmin,64px)] min-w-0 items-center gap-[2vmin] overflow-hidden whitespace-nowrap text-st-body';

/**
 * «ПГ-5b»: which card of «Допомога за столом» a printer that will not print
 * opens. A silent or never-heard PC is the button on the PC; a PC that does
 * not see its printer is the cable; everything else is not mended at the table.
 */
function printerHelp(printer: TablePrinter): GuideCardRef {
    if (printer.state === 'agent_no_device') return guideCard('printer-unseen');
    // A PC removed from the system is also `agent_offline`; only its line tells.
    if (printer.state === 'agent_offline' && !(printer.short ?? '').includes('прибрано')) {
        return guideCard('printer-pc-off');
    }
    return guideCard('printer-setup');
}

/** The wall clock in the header's corner, to the minute. */
function useMinuteClock(): string {
    const read = () =>
        new Date().toLocaleTimeString('uk-UA', {
            timeZone: 'Europe/Kyiv',
            hour: '2-digit',
            minute: '2-digit',
        });
    const [now, setNow] = useState(read);
    useEffect(() => {
        const timer = setInterval(() => setNow(read()), 15_000);
        return () => clearInterval(timer);
    }, []);
    return now;
}

/**
 * The table, and whoever is standing at it, in one line («СК-17»).
 *
 * The person is the header's subject, not the table: every scan below is
 * credited to the name drawn here, and a worker who took over a table without
 * scanning its QR must be able to see from the aisle that it still carries
 * somebody else — or nobody.
 *
 * Line one never wraps: the trade and the table, the person, the buttons,
 * and two dots — the printer's and the connection's, each with words only
 * when something is wrong. Line two is a strip of fixed height that holds the
 * one thing that matters now, in this order: the badge's «Звільнити стіл»
 * window, the badge's refusal, the sticker's word about moving this PC, a
 * printer that will not print, then the seated person's norm or today's plan
 * for a free table. Its height is reserved whether or not anything is in it,
 * so nothing below ever jumps when a sentence comes and goes.
 *
 * «Увійти паролем» stands on line one at a free table and moves into the
 * «QR входу» window at an occupied one, beside the code it is the other way
 * in to: at 1024 px the line has no room for the person's name and four
 * buttons. The window is offered whenever the free table's work area is not
 * already the code itself.
 *
 * Initials only, never the photograph. The photo route answers a signed-in
 * worker, and a station holds nothing but the kiosk cookie: every face would
 * be a 401 and then the initials anyway, one failed request per repaint.
 */
export default function StationHeader({
    code,
    view,
    isLive,
    isError,
    updatedAt,
    loginQr,
    qrTileShown = false,
    homing = null,
}: StationHeaderProps) {
    const kind = stationKindLabel(view.workplace.station_kind);
    const bound = view.binding;
    // «З-5b»: the way in for a person whose phone is in a locker. Offered
    // whoever holds the table — an occupied table is the login's own question.
    const [loginOpen, setLoginOpen] = useState(false);
    const [qrOpen, setQrOpen] = useState(false);
    // «Т-2a»: whose cabinet is open. Held as the person's id, not a flag, so a
    // seat change closes it by itself — the next person never inherits the
    // previous one's panel.
    const [cabinetFor, setCabinetFor] = useState<number | null>(null);
    const cabinetOpen = bound !== null && cabinetFor === bound.worker_id;
    // «Т-1»: a badge on this table's scanner seats its person and opens
    // their cabinet; the same badge again only reopens it.
    const badge = useBadgeSeat({ code, onSeated: setCabinetFor });
    // «Т-2b»: on a tablet, the page is also the tablet's row on «Пристрої»;
    // «О-4b»: on a PC, it is the PC's table there, and «Перенести» lands here.
    // «СК-29»: the identity the beat came under, for the corner below.
    const kioskId = useStationBeat(
        stationBeatKind(),
        code,
        view.tablet_command_waiting,
        view.tablet_screen_mark ?? null,
    );
    const kiosk = kioskIdText(kioskId);
    // «СК-20»: the scans this device still holds, and since when the server
    // has not answered — said beside the connection dot, never as a toast.
    const outbox = useOutbox();
    const clock = useMinuteClock();

    const printer = view.printer;
    const printerOk = printer === null || printer.state === 'ok';
    const offerQr = !qrTileShown && !(loginQr?.locked ?? false);

    const openPassword = () => {
        setQrOpen(false);
        setLoginOpen(true);
    };

    // The strip row: the one thing that matters now (see the doc above).
    let strip: ReactNode = null;
    if (badge.release) {
        strip = (
            <div role="status" className="flex min-w-0 flex-1 items-center gap-[2vmin]">
                <p className="min-w-0 truncate font-semibold text-warning">
                    {badge.release.text}
                    <span className="ml-[2vmin] font-normal text-ink-muted">
                        Без бейджа: «Звільнити стіл» на телефоні або в панелі
                    </span>
                </p>
                <StationButton size="header" onClick={badge.cancelRelease}>
                    Не звільняти
                </StationButton>
            </div>
        );
    } else if (badge.notice) {
        strip = (
            <p role="alert" className="min-w-0 truncate font-semibold text-danger">
                {badge.notice}
            </p>
        );
    } else if (loginQr?.signedIn && !qrTileShown) {
        // «СК-23»: a phone just sat down here. The code's tile is gone the
        // moment the table is taken, so the line says it where it is read.
        strip = (
            <p role="status" className="min-w-0 truncate font-semibold text-success">
                {signedInText(loginQr.signedIn.name, loginQr.signedIn.seated)}
            </p>
        );
    } else if (homing) {
        strip = homing;
    } else if (printer && !printerOk) {
        // Which cable to check, when the table's printer will not print.
        // «ПГ-1»: the server's short form, whole — the strip cut «…Пер…» on
        // 26.11.2026 and the repair never reached the person. The sentence
        // with its repair is drawn whole in the body. A server without
        // `short` gets the old line, cut as before.
        // «Р-27t»: over an open confirm card the strip is where the whole errand
        // is said, on one line with its repair, and the body's block leaves
        // (`PrinterNotReadyNotice` reads `data-printer-folded`). Where the
        // strip's other words leave no room for one line (1024 px with the
        // kiosk's code beside it) it takes the strip's second line, never «…».
        const line = printer.folded ? (
            <p
                data-testid="printer-strip"
                data-printer-folded=""
                className="min-w-0 font-semibold text-warning st-short:leading-[1.2] st-short:whitespace-normal"
            >
                <span className="st-short:hidden">{printer.short ?? printerLine(printer)}</span>
                <span className="hidden st-short:inline">{printer.folded}</span>
            </p>
        ) : printer.short ? (
            <p data-testid="printer-strip" className="min-w-0 font-semibold text-warning">
                {printer.short}
            </p>
        ) : (
            <p data-testid="printer-strip" className="min-w-0 truncate font-semibold text-warning">
                {printerLine(printer)}
            </p>
        );
        // «ПГ-5b» (P-174 D5 b): the press beside the sentence opens its card.
        strip = (
            <div className="flex min-w-0 items-center gap-[2vmin]">
                {line}
                <WhatToDo card={printerHelp(printer)} />
            </div>
        );
    } else if (view.batch) {
        // «Р-27»: the last print job on an assembly table. The time estimate
        // «До норми ≈ …» that stood here left the station with this pass
        // (P-82 item 4): the remainder is the person column's, in pieces.
        strip = <p className="min-w-0 truncate tnum text-ink-muted">{lastPrintText(view.batch)}</p>;
    } else if (!bound && view.plan && !qrTileShown) {
        // «И-6d»: whom today's plan puts here, before anybody sits — the
        // name a stranger reads before he scans. «Р-27n» (P-165 D6): not
        // while the free table's tile is up — its big block says it.
        const line = planText(view.plan);
        if (line) {
            strip = (
                <div className="flex min-w-0 items-center gap-[1.5vmin]">
                    {view.plan.people.length > 0 && (
                        <div className="flex shrink-0 -space-x-2">
                            {view.plan.people.map((person) => (
                                <Avatar key={person.worker_id} name={person.full_name} size="sm" />
                            ))}
                        </div>
                    )}
                    <p className="min-w-0 truncate font-semibold text-ink">{line}</p>
                </div>
            );
        }
    }

    return (
        <header className={`${STATION_TOP} flex flex-col border-b border-line pb-[0.5vmin]`}>
            {/* One line on a landscape screen. What gives way when it is
                short, in order: the bench's kind (below 1280 px the table's
                own name says it), then the post after the person's name —
                never the name, which is what the line is for. A portrait
                screen has the height to spare, so its buttons wrap instead. */}
            <div className="flex min-w-0 items-center gap-[2vmin] text-st-header portrait:flex-wrap portrait:gap-y-[1vmin]">
                <div className="flex min-w-0 shrink items-baseline gap-[1vmin]">
                    {kind && (
                        <span className="hidden shrink-0 text-ink-muted xl:inline">{`${kind} ·`}</span>
                    )}
                    <h1 className="truncate font-semibold tracking-tight text-ink">
                        {view.workplace.label_uk}
                    </h1>
                </div>

                {/* «Р-27»: the person lives in the right column now; the
                    header names the table and the cells on it — who made
                    them, in place of the client (P-82 item 3). */}
                <div className="flex min-w-[min(14rem,30vw)] flex-auto items-center gap-[1.5vmin]">
                    {bound ? (
                        <p className="min-w-0 truncate text-st-body text-ink-muted">
                            {view.cells_from ? (
                                <>
                                    {'Комірки від: '}
                                    <span className="font-semibold text-ink">
                                        {view.cells_from}
                                    </span>
                                </>
                            ) : (
                                'Виробник не вказано'
                            )}
                        </p>
                    ) : (
                        <p className="min-w-0 truncate font-semibold text-warning">Стіл вільний</p>
                    )}
                </div>

                {bound && (
                    <StationButton size="header" onClick={() => setCabinetFor(bound.worker_id)}>
                        Мій кабінет
                    </StationButton>
                )}
                {/* «КЯ-7»: the first of the two steps; the holder's badge is
                    the second, so a passer-by's tap frees nothing. */}
                {bound && (
                    <StationButton size="header" onClick={badge.askRelease}>
                        Звільнити стіл
                    </StationButton>
                )}
                {!bound && (
                    <StationButton size="header" onClick={() => setLoginOpen(true)}>
                        Увійти паролем
                    </StationButton>
                )}
                {offerQr && (
                    <StationButton size="header" onClick={() => setQrOpen(true)}>
                        QR входу
                    </StationButton>
                )}

                {/* Which machine this table prints on. Only an assembly
                    table has one; the server sends nothing for a table that
                    mints nothing, so a welder is not shown a printer he has
                    no button for. The sentence is the strip's below when
                    the printer will not print. */}
                {printer && (
                    <span
                        role="img"
                        aria-label={printerLine(printer)}
                        title={printerLine(printer)}
                        className="flex shrink-0 items-center"
                    >
                        <Dot tone={printerOk ? 'ok' : 'warn'} />
                    </span>
                )}
                {outbox.rows.length > 0 && (
                    <span className="shrink-0 text-st-body font-semibold tnum text-warning">
                        {`Черга: ${outbox.rows.length}`}
                    </span>
                )}
                <span role="status" className="flex shrink-0 items-center gap-[1vmin] text-st-body">
                    {outbox.downSince !== null ? (
                        <>
                            <Dot tone="bad" />
                            <span className="font-semibold text-danger">
                                {`Сервер недоступний з ${hmOf(outbox.downSince)}`}
                            </span>
                        </>
                    ) : isError ? (
                        <>
                            <Dot tone="bad" />
                            <span className="font-semibold text-danger">Немає зв&apos;язку</span>
                        </>
                    ) : isLive ? (
                        <>
                            <Dot tone="ok" />
                            <span className="sr-only">Наживо</span>
                        </>
                    ) : (
                        <>
                            <Dot tone="idle" />
                            {/* Below 1280 px the time stands alone beside the grey
                                dot: the line's room is the person's name's. */}
                            <span className="text-ink-subtle">
                                <span className="hidden xl:inline">Оновлено </span>
                                {updatedAt
                                    ? new Date(updatedAt).toLocaleTimeString('uk-UA', {
                                          hour: '2-digit',
                                          minute: '2-digit',
                                      })
                                    : '—'}
                            </span>
                        </>
                    )}
                </span>
                <span className="shrink-0 text-st-header font-semibold tnum text-ink">{clock}</span>
            </div>

            <div className={STRIP_ROW} aria-live="polite">
                <div className="flex min-w-0 flex-1 items-center">{strip}</div>
                {/* «Р-27»: the break, always in the strip and never wrapped. */}
                <span
                    data-testid="station-break"
                    className="inline-flex shrink-0 items-center gap-[0.5em] rounded-sm border border-batch-chip-line bg-batch-chip px-[0.75em] py-[0.3em] font-semibold text-ink"
                >
                    <span
                        aria-hidden="true"
                        className={`size-[0.5em] shrink-0 rounded-full ${
                            view.next_break?.now
                                ? 'bg-batch-wait'
                                : view.next_break
                                  ? 'bg-batch-info'
                                  : 'bg-line-strong'
                        }`}
                    />
                    {breakText(view.next_break)}
                </span>
                {/* Who may take this table («О-4»), when a foreman has
                    narrowed it: a fact about the bench, legible to whoever
                    walks up to it. An open table says nothing — a notice on
                    every table in the hall is a notice nobody reads. */}
                {view.allowed_posts_labels.length > 0 && !badge.release && (
                    <p className="max-w-[45%] shrink-0 truncate text-ink-muted">
                        {`Стіл для: ${view.allowed_posts_labels.join(', ')}`}
                    </p>
                )}
                {/* «СК-29»: the kiosk identity, beside the table's code — what
                    the admin compares with this PC's row on «Пристрої». */}
                {kiosk && (
                    <p className="shrink-0 font-mono tnum text-ink-subtle">{`${code} · ${kiosk}`}</p>
                )}
            </div>

            {cabinetOpen && (
                <StationCabinet
                    code={code}
                    view={view}
                    onClose={() => setCabinetFor(null)}
                    onAskPin={() => setLoginOpen(true)}
                />
            )}

            {badge.occupant && (
                <StationOccupiedModal
                    isOpen
                    tableLabel={view.workplace.label_uk}
                    occupant={badge.occupant}
                    occupantChanged={badge.occupantChanged}
                    pending={badge.pending}
                    onCancel={badge.cancel}
                    onDisplace={badge.displace}
                />
            )}

            <Modal
                isOpen={qrOpen}
                onClose={() => setQrOpen(false)}
                title={`Вхід за стіл «${view.workplace.label_uk}»`}
                size="md"
                footer={
                    <div className="flex flex-wrap justify-end gap-3">
                        <StationButton size="header" onClick={openPassword}>
                            Увійти паролем
                        </StationButton>
                        <StationButton size="header" onClick={() => setQrOpen(false)}>
                            Закрити
                        </StationButton>
                    </div>
                }
            >
                {loginQr ? (
                    <StationLoginQrCard qr={loginQr} />
                ) : (
                    <p className="text-st-body text-ink-muted">
                        Код входу з телефону ще не надійшов. Увійдіть паролем.
                    </p>
                )}
                {/* «СК-55», E10: right above «Увійти паролем» in the footer. */}
                <p className="mt-4 text-st-body text-ink-muted">
                    {WHERE_THE_TABLE_PASSWORD_IS_SET}
                </p>
            </Modal>

            <StationLoginModal
                isOpen={loginOpen}
                onClose={() => setLoginOpen(false)}
                code={code}
                tableLabel={view.workplace.label_uk}
            />
        </header>
    );
}
