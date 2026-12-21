import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Navigate, useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import { productionApi, type StationView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { useStationChannel } from '@/hooks/useStationChannel';
import { useStationLoginQr } from '@/hooks/useStationLoginQr';
import AssemblyStation from './AssemblyStation';
import { kioskIdText } from './kioskIdentity';
import KioskUnlockScreen from './KioskUnlockScreen';
import { applyKioskViewport } from './kioskViewport';
import ScanFlash from './ScanFlash';
import {
    ScanFlashContext,
    useScanFlash,
    type RaiseScanFlash,
    type ScanFlashEvent,
} from './scanFlashCue';
import { classifyScan } from './scans';
import { sittingKey, useSittingReset } from './sitting';
import { noEnterScanText, quotedScan, stationErrorText } from './stationErrors';
import StationHeader from './StationHeader';
import { StationChromeContext, useStationChrome } from './stationChrome';
import { StationChromeLayer } from './StationChromeLayer';
import { ASSEMBLY_DESK_ON, deskApplies, useLandscape } from './desk/deskLayout';
import { forgetHomedCode, readHomedCode, readMovedOff, tableCodeFromScan } from './stationHoming';
import StationInstructions from './StationInstructions';
import { StationHelpProvider } from '@/features/guide/stationHelp';
import { StationLoginContext, type StationLoginContextValue } from './stationLogin';
import { LoginQrTile } from './StationLoginQrCard';
import {
    STATE_SCREEN,
    STATE_TEXT,
    STATE_TITLE,
    STATION_MAIN,
    STATION_ROOT,
    STATION_TOP,
    STATION_WORK_MAIN,
} from './stationStyles';
import PackingStation from './PackingStation';
import TestingStation from './TestingStation';
import { useOutboxFlusher } from './useOutbox';
import { stationBeatKind, useStationBeat } from './useStationBeat';
import { useTabletHome, unboundTabletText } from './useTabletHome';
import { NOT_LISTENING, useScreenListens } from './useScreenListens';
import { useStationHoming, type StationHoming } from './useStationHoming';
import { StationButton } from './StationButton';
import { useWedgeScanner } from './useWedgeScanner';
import WeldSolderStation from './WeldSolderStation';

/**
 * The safety net under the socket. A `station:<code>` push refetches at once;
 * this catches the push that never came — a socket that died quietly, or one
 * the server refused — so a station is never more than half a minute stale.
 */
const STATION_POLL_MS = 30_000;

/**
 * «СК-26»: the line of a page that hears no scanner. An opaque raised ground
 * with the warning colour on the edge and in the words, as `ViewAsBanner`'s
 * (a solid `bg-warning` under text measures 1.8:1). Under the scan flash's
 * rung, so a scan's own answer is never covered by it.
 */
const NOT_LISTENING_LINE =
    'fixed inset-x-0 top-0 z-[999996] m-0 border-b-2 border-warning bg-surface-raised px-[2vmin] py-[1vmin] text-center text-st-header font-semibold text-warning';

/**
 * One wall PC at one table, at `/station/:code` — or at the bare `/station`,
 * where it works out its own table from the sticker on the bench («О-4»).
 *
 * The step machine is KIOSK_LOCKED → the tablet's own unlock screen → READY,
 * and it is DERIVED from the station query rather than kept: only the server
 * knows whether this browser holds a valid kiosk cookie (the cookie is
 * httpOnly, and a rotated password leaves one behind that looks fine), so a
 * 401 from GET /station is the lock, and nothing about it is stored. Nothing
 * personal is stored either — who stands at the table lives in
 * `workplace_bindings` and arrives with every poll. The one thing the profile
 * does hold is the table code itself, which is what lets the kiosk unit be the
 * same on every PC in the plant.
 */
export default function StationApp() {
    const params = useParams<{ code: string }>();
    // The server's own reading of a code (`production_service._workplace`
    // strips and lower-cases it). Normalised once here, because the socket
    // topic accepts lower case only: /station/WELD_1 would load and scan, and
    // its `station:` subscription would be refused without a word.
    const code = (params.code ?? '').trim().toLowerCase();
    const queryClient = useQueryClient();

    // «СК-38»: a tablet's table is the server's word, so its bare `/station`
    // asks, and the code in storage is only for when nobody answers.
    const [onTablet] = useState(() => stationBeatKind() === 'tablet');
    // A tablet moved off this table whose start URL still names it. A tablet
    // nobody moved has nothing in that key, and its old URL works as it did.
    const movedOffHere = code !== '' && onTablet && readMovedOff() === code;

    const station = useQuery({
        queryKey: productionKeys.station(code),
        queryFn: () => productionApi.getStation(code),
        enabled: code !== '' && !movedOffHere,
        refetchInterval: STATION_POLL_MS,
        refetchIntervalInBackground: true,
        // An answer from the server is final until the next poll: retrying a
        // 401 three times only delays the unlock screen. A network failure or
        // a 5xx while the backend boots is worth the retries.
        retry: (failureCount, error) =>
            failureCount < 3 && !(error instanceof ApiError && error.status < 500),
    });

    // «СК-13»: a code the server says no table has — a table renamed or
    // retired under a PC that still opens the old one. There is no bench here
    // to leave, so the page is treated as unseated: the first sticker homes it
    // at once, and it beats as a PC that knows no table, which is what lets
    // «Пристрої» move it.
    const missing =
        code !== '' && station.error instanceof ApiError && station.error.status === 404;

    // «СК-14»: the whole-screen flash, raised by whatever answers a scan and
    // drawn once, below. Kept here rather than in a work screen so the bare
    // `/station` flashes too, and so a flash outlives the navigation a sticker
    // starts. Numbered here, so the same refusal twice is two flashes.
    const [flashEvent, setFlashEvent] = useState<ScanFlashEvent | null>(null);
    const flashSeq = useRef(0);
    const raiseFlash = useCallback<RaiseScanFlash>((cue) => {
        // «Р-27p»: a refusal ends by itself eight seconds on, or at a touch;
        // «Брак» still takes it down at once with a null.
        if (cue === null) {
            setFlashEvent(null);
            return;
        }
        flashSeq.current += 1;
        setFlashEvent({ ...cue, id: flashSeq.current });
    }, []);
    // «Р-27r» (P-176 D7): the card on the glass, its sound and its motion are
    // the sitting person's. A change of who sits takes it down at once, so
    // the next person is never greeted by the previous one's refusal.
    useSittingReset(station.data ? sittingKey(station.data) : '', () => setFlashEvent(null));

    // The bench's own sticker moves this PC («О-4»). Armed on every station
    // screen, the locked one included: a PC carried to another table is
    // carried before anyone signs in.
    const homing = useStationHoming({
        // A missing table counts as none: with its code here the hook would
        // take it for a working bench and ask for the sticker twice.
        code: missing ? '' : code,
        label: missing ? null : (station.data?.workplace.label_uk ?? null),
        occupiedBy: missing ? null : (station.data?.binding?.full_name ?? null),
        flash: raiseFlash,
    });

    // The next boot must not open the dead code again. Only the code that is
    // missing is forgotten: a hand-typed URL must not unseat the PC's bench.
    useEffect(() => {
        if (missing) forgetHomedCode(code);
    }, [missing, code]);

    // «СК-17»: the station is a kiosk screen — no zoom, no page scroll, and
    // the `html.kiosk` class the stylesheet keys that on. Restored on leave.
    useEffect(applyKioskViewport, []);

    // «СК-26»: a page without the keyboard focus hears no scanner; the line
    // at the top says so, and a tap anywhere gives the focus back.
    const rootRef = useRef<HTMLDivElement>(null);
    const { listening } = useScreenListens(rootRef);

    // Read once, at mount: where this PC was left. The homing hook navigates
    // by itself when a sticker moves it, so nothing here has to watch the key
    // — and a value re-read mid-render could redirect a working station.
    const [homedAtMount] = useState(readHomedCode);

    const unlock = async (password: string) => {
        // Rejects with the server's sentence on a wrong password, which the
        // unlock screen shows. On success the refetch carries the new cookie
        // and the screen below moves to READY by itself. «СК-28»: the code
        // binds the cookie to this table.
        await authApi.unlockKiosk(password, code || undefined);
        await queryClient.invalidateQueries({ queryKey: productionKeys.station(code) });
    };

    // A PC that knows its table opens it, whatever the unit's URL said. The
    // redirect replaces rather than pushes: a kiosk has no Back button, and a
    // history entry nobody can reach is a history entry that only breaks the
    // next redirect.
    if (code === '' && homedAtMount !== null && !onTablet) {
        return <Navigate to={`/station/${homedAtMount}`} replace />;
    }

    // The bare `/station` asks the server where this tablet belongs now.
    if (movedOffHere) {
        return <Navigate to="/station" replace />;
    }

    const error = station.error;
    let content: ReactNode = null;
    /** The work screen is up, and draws its own header. */
    let working = false;

    if (code === '' && onTablet) {
        content = <TabletHomeScreen homing={homing} onUnlock={unlock} />;
    } else if (code === '') {
        content = <UnhomedScreen homing={homing} />;
    } else if (missing) {
        // The server's sentence first — it names the code that is gone —
        // then the way out, exactly as the bare `/station` gives it.
        content = <UnhomedScreen homing={homing} reason={stationErrorText(error)} />;
    } else if (error instanceof ApiError && error.status === 401) {
        content = <LockedScreen sentence={stationErrorText(error)} onUnlock={unlock} />;
    } else if (error instanceof ApiError && error.status < 500) {
        // Off the factory LAN (403): the server's sentence names the repair,
        // and the poll keeps asking, so a cable plugged back in brings the
        // station back without a touch.
        content = (
            <div className={`${STATION_MAIN} ${STATE_SCREEN}`}>
                <p role="alert" className={STATE_TITLE}>
                    {stationErrorText(error)}
                </p>
            </div>
        );
    } else if (station.data) {
        working = true;
        // A failed background poll keeps the last good screen: the badge in
        // the header says «Немає зв'язку», and a station that blanked itself
        // on every network blip would stop the table for nothing.
        content = (
            <StationScreen
                // Keyed by the table: the code machine is built for one table.
                key={code}
                code={code}
                view={station.data}
                isError={station.isError}
                updatedAt={station.dataUpdatedAt}
                // Only while there is something to say: an element that
                // renders nothing still won the strip's priority and kept
                // every line below it off the screen («Р-27»).
                homing={homing.pending || homing.notice ? <HomingNotice homing={homing} /> : null}
            />
        );
    } else if (error) {
        // No answer at all and nothing to show: the backend is still booting
        // after a power cut, or the network is down.
        content = (
            <div className={`${STATION_MAIN} ${STATE_SCREEN}`}>
                <p role="alert" className={STATE_TITLE}>
                    {stationErrorText(error)}
                </p>
                <p className={STATE_TEXT}>Стіл сам спробує ще раз за пів хвилини.</p>
                <StationButton
                    isLoading={station.isFetching}
                    onClick={() => void station.refetch()}
                >
                    Спробувати зараз
                </StationButton>
            </div>
        );
    }

    // `content` stays null while the first answer is on its way from the same
    // LAN: the root below is the box that will hold it, as App.tsx's
    // RouteFallback is — a spinner would be a layout shift in waiting.
    //
    // The work screen draws its own header, with the sticker's word in its
    // strip row; every other screen gets the word in the header's row here.
    return (
        <ScanFlashContext.Provider value={raiseFlash}>
            <div
                ref={rootRef}
                data-testid="station-root"
                tabIndex={-1}
                className={`${STATION_ROOT} outline-none`}
            >
                {!working && (
                    <div className={STATION_TOP}>
                        <HomingNotice homing={homing} />
                    </div>
                )}
                {content}
            </div>
            {/* Fixed over the header row, so it takes no height from the one
                screen («СК-17») and never sits on the scan's answer below. */}
            {!listening && (
                <p role="alert" className={NOT_LISTENING_LINE}>
                    {NOT_LISTENING}
                </p>
            )}
            <ScanFlash event={flashEvent} />
        </ScanFlashContext.Provider>
    );
}

/**
 * The lock card. The gate's own sentence comes first, verbatim: it is what
 * tells a locked station from a station whose password was rotated —
 * «Пароль планшета змінено…» — and the card below cannot say which it is.
 */
function LockedScreen({
    sentence,
    onUnlock,
}: {
    sentence: string;
    onUnlock: (password: string) => Promise<void>;
}) {
    return (
        <div className={`${STATION_MAIN} ${STATE_SCREEN}`}>
            <p role="alert" className="max-w-[40ch] text-st-header font-semibold text-warning">
                {sentence}
            </p>
            <KioskUnlockScreen onUnlock={onUnlock} />
        </div>
    );
}

/**
 * «О-4d»: a whole scan that is not a table sticker. A badge has its own
 * sentence, with none of its digits (M2-21a, F13): this screen has no table
 * to seat anybody at yet, so the person only needs the order of the two scans.
 */
function notAStickerText(text: string): string {
    if (classifyScan(text).kind === 'badge') {
        return 'Спершу відскануйте наклейку столу, потім бейдж';
    }
    return `Прочитано ${quotedScan(text)} - це не наклейка столу. Потрібен QR наклейки з адресою …/w/<код столу>`;
}

/**
 * A PC out of the box, or one whose kiosk profile was wiped («О-4», «О-4c»,
 * «О-4d»). The sticker lives on the TABLE, never on the monitor, which is
 * what makes this screen an instruction rather than a dead end.
 *
 * Two ways out. The sticker, read by `useStationHoming` above this screen;
 * or «Пристрої»: the page beats with no code, so the panel lists it as
 * «ПК ще не знає свого столу», and a move sent from there arrives on the
 * beat's answer and is executed exactly as a sticker is.
 *
 * The screen is never silent about a scan (the owner at station-3 on
 * 24.10.2026: a scanner that beeped and a screen that said nothing). A burst
 * without Enter and a scan that is not a sticker each leave a sentence here,
 * and a sticker the server refused leaves the homing hook's; each stays until
 * the next scan. The work screens name a burst without Enter too («СК-12»,
 * through their scanner notice); a whole scan is theirs to answer.
 *
 * Since «СК-13» (28.10.2026) it is also what `/station/<code>` shows when the
 * server answers 404 — a table renamed under the PC — with the server's
 * sentence (`reason`) above it: before, that page said the sentence and
 * nothing else, mounted no beat, and wanted the sticker scanned twice.
 */
function UnhomedScreen({ homing, reason }: { homing: StationHoming; reason?: string }) {
    const said = useUnhomedScanWords(homing);

    // «СК-29»: the kiosk identity, if this page holds a cookie at all.
    const kioskId = useStationBeat(stationBeatKind(), null, false);
    const kiosk = kioskIdText(kioskId);

    return (
        <div className={`${STATION_MAIN} ${STATE_SCREEN}`}>
            {reason && (
                <p role="alert" className="max-w-[40ch] text-st-header font-semibold text-warning">
                    {reason}
                </p>
            )}
            <p className={STATE_TITLE}>Цей ПК ще не знає, за яким столом стоїть.</p>
            <p className={STATE_TEXT}>
                Відскануйте наклейку столу сканером цього ПК - і екран відкриє цей стіл.
            </p>
            <p className={STATE_TEXT}>
                Або попросіть керівника: «Пристрої» → цей ПК → «Перенести на стіл…»
            </p>
            <ScanWords said={said} />
            {kiosk && <p className="text-st-body tnum text-ink-subtle">{kiosk}</p>}
        </div>
    );
}

/**
 * A tablet on the bare `/station`, its start address on every tablet («СК-38»).
 *
 * The beat asks the server which table the kiosk cookie is bound to, and a
 * bound tablet leaves this screen as soon as it answers. An unbound one says
 * its name and the place that seats it, and keeps beating: the office sees it
 * on «Пристрої → Планшети», and the move arrives on a beat like any command.
 * No cookie yet is the lock card, the same one a table's page shows.
 */
function TabletHomeScreen({
    homing,
    onUnlock,
}: {
    homing: StationHoming;
    onUnlock: (password: string) => Promise<void>;
}) {
    const said = useUnhomedScanWords(homing);
    const { home, askAgain } = useTabletHome();

    switch (home.state) {
        case 'asking':
            return null;
        case 'locked':
            return (
                <LockedScreen
                    sentence={home.sentence}
                    onUnlock={async (password) => {
                        await onUnlock(password);
                        askAgain();
                    }}
                />
            );
        case 'unbound': {
            const kiosk = kioskIdText(home.kioskId);
            return (
                <div className={`${STATION_MAIN} ${STATE_SCREEN}`}>
                    <p className={`${STATE_TITLE} max-w-[40ch]`}>{unboundTabletText(home.name)}</p>
                    <ScanWords said={said} />
                    {kiosk && <p className="text-st-body tnum text-ink-subtle">{kiosk}</p>}
                </div>
            );
        }
        case 'refused':
            return (
                <div className={`${STATION_MAIN} ${STATE_SCREEN}`}>
                    <p role="alert" className={STATE_TITLE}>
                        {home.sentence}
                    </p>
                </div>
            );
        case 'unreachable':
            return (
                <div className={`${STATION_MAIN} ${STATE_SCREEN}`}>
                    <p role="alert" className={STATE_TITLE}>
                        {home.sentence}
                    </p>
                    <p className={STATE_TEXT}>Планшет сам спробує ще раз за хвилину.</p>
                </div>
            );
    }
}

/** The screen with no table is never silent about a scan («О-4d»): its sentence, or null. */
function useUnhomedScanWords(homing: StationHoming): string | null {
    const [said, setSaid] = useState<string | null>(null);
    const { dismiss } = homing;
    const flash = useScanFlash();

    // Each sentence is also the red flash's («СК-14»); a sticker's flash is
    // the homing hook's, green when it homes and red when it is refused.
    const onScan = useCallback(
        (text: string) => {
            if (tableCodeFromScan(text) !== null) {
                // The homing hook answers a sticker.
                setSaid(null);
                return;
            }
            dismiss();
            const sentence = notAStickerText(text);
            setSaid(sentence);
            flash({ tone: 'refused', text: sentence });
        },
        [dismiss, flash],
    );
    const onIncomplete = useCallback(
        (text: string) => {
            dismiss();
            const sentence = noEnterScanText(text);
            setSaid(sentence);
            flash({ tone: 'refused', text: sentence });
        },
        [dismiss, flash],
    );
    useWedgeScanner({ enabled: true, onScan, onIncomplete });
    return said;
}

function ScanWords({ said }: { said: string | null }) {
    if (!said) return null;
    return (
        <p
            role="status"
            className="max-w-[60ch] rounded-md bg-warning/10 px-[2vmin] py-[1vmin] text-center text-st-header font-semibold text-warning"
        >
            {said}
        </p>
    );
}

interface StationScreenProps {
    code: string;
    view: StationView;
    isError: boolean;
    updatedAt: number | undefined;
    /** The sticker's word about moving this PC, for the header's strip row. */
    homing: ReactNode;
}

/**
 * The unlocked station: the header, the work and its actions, and the
 * instructions on the right edge («СК-17»: one screen, three rows).
 *
 * The `/ws` is opened here, once the station is unlocked: the server reads
 * the kiosk cookie from the socket's handshake, so a socket opened on the lock
 * screen would stay refused after the password went in. One socket carries
 * both the table's change signal and its login code («СК-9a»), and the code
 * is shared with the work screens through `StationLoginContext`: a free table
 * that has done nothing yet gives it the whole work area, and the header
 * offers it behind «QR входу» whenever it is not there.
 */
function StationScreen({ code, view, isError, updatedAt, homing }: StationScreenProps) {
    const queryClient = useQueryClient();
    // «СК-20»: the page's one flusher of the scans kept on this device.
    useOutboxFlusher();
    // A refused kiosk refuses the station's own GET as well: asking it again
    // turns the screen into the lock card that says why.
    const loginQr = useStationLoginQr(code, () => {
        void queryClient.invalidateQueries({ queryKey: productionKeys.station(code) });
    });
    const isLive = useStationChannel(
        `station:${code}`,
        [productionKeys.station(code)],
        true,
        loginQr.listener,
    );
    const [qrTileShown, setTileShown] = useState(false);
    const tableLabel = view.workplace.label_uk;
    const plan = view.plan ?? null;
    // «Р-27n»: who may sit here — today's plan first, else the table's own
    // posts; the free tile's «Сідає будь-хто з постом: …».
    const posts = plan && plan.posts.length > 0 ? plan.posts : view.allowed_posts_labels;
    const login = useMemo<StationLoginContextValue>(
        () => ({ qr: loginQr, tableLabel, code, plan, posts, setTileShown }),
        [loginQr, tableLabel, code, plan, posts],
    );
    // «Р-27w-1» (P-217 W2): the badge, the beat, the outbox and the windows,
    // mounted once here whichever frame draws the screen.
    const chrome = useStationChrome({
        code,
        view,
        isLive,
        isError,
        updatedAt,
        loginQr,
        qrTileShown,
        homing,
    });
    // W1: the assembly desk while somebody holds an assembly table, on a
    // screen lying on its side; today's frame everywhere else. Off since
    // 21.12.2026 («Р-27z-8»): every table draws today's frame.
    const desk = deskApplies(view, useLandscape(), ASSEMBLY_DESK_ON);

    return (
        <StationLoginContext.Provider value={login}>
            <StationChromeContext.Provider value={chrome}>
                {/* «ПГ-5b»: one sheet state for the header, the work and the
                    sheet, so «Що робити?» anywhere opens the sheet at a card. */}
                <StationHelpProvider>
                    {/* The slot stays when the desk takes the screen, so the
                        work below keeps its place and its state. */}
                    {!desk && (
                        <StationHeader
                            code={code}
                            view={view}
                            isLive={isLive}
                            isError={isError}
                            updatedAt={updatedAt}
                            loginQr={loginQr}
                            qrTileShown={qrTileShown}
                            homing={homing}
                        />
                    )}
                    <StationWork code={code} view={view} desk={desk} />
                    {/* «З-11»: the instructions for the current article and this
                        table's trade, as a sheet over the right edge; the desk
                        opens it from its own header. */}
                    <StationInstructions view={view} edge={!desk} />
                    <StationChromeLayer chrome={chrome} view={view} />
                </StationHelpProvider>
            </StationChromeContext.Provider>
        </StationLoginContext.Provider>
    );
}

/**
 * What the last sticker did («О-4»): one line in the header's strip row on a
 * work screen, the header row itself on any other.
 *
 * A strip rather than a screen of its own: the table under it goes on working
 * while somebody walks a PC past it with a scanner in hand, and a move that
 * has not been confirmed must not take the bench's screen away.
 */
function HomingNotice({ homing }: { homing: StationHoming }) {
    const { notice, pending } = homing;
    if (!pending && !notice) return null;

    return (
        <p
            role="status"
            className={`min-w-0 truncate rounded-md px-[2vmin] py-[0.5vmin] text-st-body font-semibold ${
                pending ? 'bg-accent/10 text-ink' : 'bg-warning/10 text-warning'
            }`}
        >
            {pending
                ? `Відскануйте наклейку ще раз за ${pending.secondsLeft} с, щоб перенести цей ПК на стіл «${pending.label}».`
                : notice}
        </p>
    );
}

/** The table's own screen, chosen by what the table is for. */
function StationWork({
    code,
    view,
    desk = false,
}: {
    code: string;
    view: StationView;
    desk?: boolean;
}) {
    const { workplace } = view;

    if (!workplace.is_active) {
        return (
            <div className={`${STATION_MAIN} ${STATE_SCREEN}`}>
                <p className={STATE_TITLE}>
                    {`Стіл «${workplace.label_uk}» вимкнено. Попросіть керівника зміни увімкнути його.`}
                </p>
            </div>
        );
    }

    // The stage this table records RIGHT NOW («О-4»), not the stage stored on
    // the row: a bench whose kind was never set records the trade of whoever
    // is standing at it, and `record_scan` would take the very next scan. A
    // screen keyed on the stored kind would draw «no stage set» over a table
    // that is working. Assembly and testing are never answered by a post, so
    // for those two the server's answer and the row are the same value.
    //
    // Keyed by it as well: a table switched from welding to soldering
    // mid-shift is a different screen and must not carry the last one's
    // feedback over -- nor may a kind-less bench carry a welder's feedback
    // into the solderer who takes it next.
    switch (view.effective_kind) {
        case 'assembly':
            return <AssemblyStation key="assembly" code={code} view={view} desk={desk} />;
        case 'welding':
        case 'soldering':
            return (
                <WeldSolderStation
                    key={view.effective_kind}
                    code={code}
                    view={view}
                    kind={view.effective_kind}
                />
            );
        case 'testing':
            return <TestingStation key="testing" code={code} view={view} />;
        case 'packing':
            return <PackingStation key="packing" code={code} view={view} />;
        case null:
            return <BenchWithoutAStage view={view} />;
    }
}

/**
 * A table whose stage nobody set, and nobody at it answers for («О-4»).
 *
 * Two situations, and only one of them is a fault. With nobody bound the
 * screen is the table's one code («СК-23»): a phone signs in and sits down
 * with it, and a bench whose laminated label peeled off still has a way in. With somebody bound whose post names no stage, the sentence is the one
 * `record_scan` would refuse with -- the post, and the two repairs -- because
 * the person is already standing there and should not have to scan a pack to
 * find that out.
 */
function BenchWithoutAStage({ view }: { view: StationView }) {
    const { workplace, binding } = view;

    if (binding) {
        return (
            <div className={`${STATION_WORK_MAIN} ${STATE_SCREEN}`}>
                <p className={STATE_TITLE}>
                    {binding.post_label
                        ? `Посада «${binding.post_label}» не має етапу сканування.`
                        : 'Посаду не вказано, тому етап сканування невідомий.'}
                </p>
                <p className={STATE_TEXT}>
                    {`Оберіть стіл, де етап задано, або попросіть бригадира задати етап столу «${workplace.label_uk}».`}
                </p>
            </div>
        );
    }

    // «СК-23»: the table's own screen is the table's one code — the same
    // code the free table of any other stage shows, which signs a phone in
    // AND seats it here. The static `/w/<code>` symbol that stood here was a
    // second code beside it, and two symbols side by side are two symbols
    // somebody scans in the wrong order.
    return (
        <div className={STATION_WORK_MAIN}>
            <LoginQrTile />
        </div>
    );
}
