import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Navigate, useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { QRCodeSVG } from 'qrcode.react';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import { productionApi, type StationView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { useStationChannel } from '@/hooks/useStationChannel';
import { useStationLoginQr } from '@/hooks/useStationLoginQr';
import { applyKioskViewport } from '@/TabletApp/kioskViewport';
import KioskUnlockScreen from '@/TabletApp/screens/KioskUnlockScreen';
import AssemblyStation from './AssemblyStation';
import { kioskIdText } from './kioskIdentity';
import ScanFlash from './ScanFlash';
import {
    ScanFlashContext,
    useScanFlash,
    type RaiseScanFlash,
    type ScanFlashEvent,
} from './scanFlashCue';
import { noEnterScanText, quotedScan, stationErrorText } from './stationErrors';
import StationHeader from './StationHeader';
import { forgetHomedCode, readHomedCode, tableCodeFromScan } from './stationHoming';
import StationInstructions from './StationInstructions';
import { StationLoginContext, type StationLoginContextValue } from './stationLogin';
import {
    STATE_SCREEN,
    STATE_TEXT,
    STATE_TITLE,
    STATION_MAIN,
    STATION_ROOT,
    STATION_TOP,
    STATION_WORK_MAIN,
} from './stationStyles';
import TestingStation from './TestingStation';
import { useOutboxFlusher } from './useOutbox';
import { stationBeatKind, useStationBeat } from './useStationBeat';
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

    const station = useQuery({
        queryKey: productionKeys.station(code),
        queryFn: () => productionApi.getStation(code),
        enabled: code !== '',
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
        flashSeq.current += 1;
        setFlashEvent({ ...cue, id: flashSeq.current });
    }, []);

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
    if (code === '' && homedAtMount !== null) {
        return <Navigate to={`/station/${homedAtMount}`} replace />;
    }

    const error = station.error;
    let content: ReactNode = null;
    /** The work screen is up, and draws its own header. */
    let working = false;

    if (code === '') {
        content = <UnhomedScreen homing={homing} />;
    } else if (missing) {
        // The server's sentence first — it names the code that is gone —
        // then the way out, exactly as the bare `/station` gives it.
        content = <UnhomedScreen homing={homing} reason={stationErrorText(error)} />;
    } else if (error instanceof ApiError && error.status === 401) {
        content = (
            <div className={`${STATION_MAIN} ${STATE_SCREEN}`}>
                {/* The gate's own sentence, verbatim. It is what tells a
                    locked station from a station whose password was
                    rotated — «Пароль планшета змінено…» — and the unlock
                    card below cannot say which of the two this is. */}
                <p role="alert" className="max-w-[40ch] text-st-header font-semibold text-warning">
                    {stationErrorText(error)}
                </p>
                <KioskUnlockScreen onUnlock={unlock} />
            </div>
        );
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
                code={code}
                view={station.data}
                isError={station.isError}
                updatedAt={station.dataUpdatedAt}
                homing={<HomingNotice homing={homing} />}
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
                <p className={STATE_TEXT}>Станція сама спробує ще раз за пів хвилини.</p>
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

/** «О-4d»: a whole scan that is not a table sticker. */
function notAStickerText(text: string): string {
    return `Прочитано «${quotedScan(text)}» — це не наклейка стола. Потрібен QR наклейки з адресою …/w/<код стола>`;
}

/**
 * A PC out of the box, or one whose kiosk profile was wiped («О-4», «О-4c»,
 * «О-4d»). The sticker lives on the TABLE, never on the monitor, which is
 * what makes this screen an instruction rather than a dead end.
 *
 * Two ways out. The sticker, read by `useStationHoming` above this screen;
 * or «Пристрої»: the page beats with no code, so the panel lists it as
 * «ПК ще не знає свого стола», and a move sent from there arrives on the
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
    const [said, setSaid] = useState<string | null>(null);
    const { dismiss } = homing;
    const flash = useScanFlash();

    // «СК-29»: the kiosk identity, if this page holds a cookie at all.
    const kioskId = useStationBeat(stationBeatKind(), null, false);
    const kiosk = kioskIdText(kioskId);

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

    return (
        <div className={`${STATION_MAIN} ${STATE_SCREEN}`}>
            {reason && (
                <p role="alert" className="max-w-[40ch] text-st-header font-semibold text-warning">
                    {reason}
                </p>
            )}
            <p className={STATE_TITLE}>Цей ПК ще не знає, за яким столом стоїть.</p>
            <p className={STATE_TEXT}>
                Відскануйте наклейку столу сканером цього ПК — і екран відкриє цей стіл.
            </p>
            <p className={STATE_TEXT}>
                Або попросіть керівника: «Пристрої» → цей ПК → «Перенести на стіл…»
            </p>
            {said && (
                <p
                    role="status"
                    className="max-w-[60ch] rounded-md bg-warning/10 px-[2vmin] py-[1vmin] text-center text-st-header font-semibold text-warning"
                >
                    {said}
                </p>
            )}
            {kiosk && <p className="text-st-body tnum text-ink-subtle">{kiosk}</p>}
        </div>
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
    const loginQr = useStationLoginQr(() => {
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
    const login = useMemo<StationLoginContextValue>(
        () => ({ qr: loginQr, tableLabel, setTileShown }),
        [loginQr, tableLabel],
    );

    return (
        <StationLoginContext.Provider value={login}>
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
            <StationWork code={code} view={view} />
            {/* «З-11»: the instructions for the current article and this
                table's trade, as a sheet over the right edge. */}
            <StationInstructions view={view} />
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
function StationWork({ code, view }: { code: string; view: StationView }) {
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
            return <AssemblyStation key="assembly" code={code} view={view} />;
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
        case null:
            return <BenchWithoutAStage code={code} view={view} />;
    }
}

/**
 * A table whose stage nobody set, and nobody at it answers for («О-4»).
 *
 * Two situations, and only one of them is a fault. With nobody bound the
 * screen becomes the table's own sticker: the code is what a phone needs, and
 * a bench whose laminated label peeled off would otherwise have no way in at
 * all. With somebody bound whose post names no stage, the sentence is the one
 * `record_scan` would refuse with -- the post, and the two repairs -- because
 * the person is already standing there and should not have to scan a pack to
 * find that out.
 */
function BenchWithoutAStage({ code, view }: { code: string; view: StationView }) {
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

    // `/workplaces/{id}/qr.png` sits behind MANAGE_PRODUCTION and this browser
    // holds nothing but the kiosk cookie, so the symbol is drawn here rather
    // than fetched. The trailing slash goes the way the server drops it
    // (`services/workplace_qr.py`), or the wall would show a different address
    // from the sticker taped to the bench.
    const root = view.qr_base_url.endsWith('/') ? view.qr_base_url.slice(0, -1) : view.qr_base_url;

    // The phone-login code is behind the header's «QR входу» here: this
    // screen is already a code, the table's own, and two symbols side by
    // side are two symbols somebody scans in the wrong order.
    return (
        <div
            className={`${STATION_WORK_MAIN} flex items-center justify-center gap-[5vmin] portrait:flex-col`}
        >
            {/* White, and not a token: a camera reads the symbol off the
                quiet zone around it, which has to stay white on any theme
                the wall is set to. */}
            <div className="aspect-square h-[min(56vmin,100%)] shrink-0 rounded-lg bg-white p-[2vmin] portrait:h-auto portrait:w-[min(56vmin,100%)]">
                <QRCodeSVG
                    value={`${root}/w/${code}`}
                    size={512}
                    title={`QR-код стола «${workplace.label_uk}»`}
                    className="h-full w-full"
                />
            </div>
            <div className="flex max-w-[34ch] flex-col gap-[2vmin]">
                <p className="text-st-battery font-bold text-ink">
                    {`Стіл «${workplace.label_uk}» вільний`}
                </p>
                <p className="text-st-body text-ink">
                    Відскануйте цей код телефоном, щоб зайняти стіл, або натисніть «Увійти паролем».
                </p>
                <p className="text-st-header font-semibold tnum text-ink-muted">{`Код стола: ${code}`}</p>
            </div>
        </div>
    );
}
