import { useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import { productionApi, type StationView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button } from '@/components/ui';
import KioskUnlockScreen from '@/TabletApp/screens/KioskUnlockScreen';
import AssemblyStation from './AssemblyStation';
import { stationErrorText } from './stationErrors';
import StationHeader from './StationHeader';
import {
    STATE_SCREEN,
    STATE_TEXT,
    STATE_TITLE,
    STATION_BODY,
    STATION_ROOT,
    STATION_WORK,
} from './stationStyles';
import TestingStation from './TestingStation';
import WeldSolderStation from './WeldSolderStation';

/**
 * The safety net under the socket. A `station:<code>` push refetches at once;
 * this catches the push that never came — a socket that died quietly, or one
 * the server refused — so a station is never more than half a minute stale.
 */
const STATION_POLL_MS = 30_000;

/**
 * One wall PC at one table, at `/station/:code` (batch «З», 11.09.2026).
 *
 * The step machine is KIOSK_LOCKED → the tablet's own unlock screen → READY,
 * and it is DERIVED from the station query rather than kept: only the server
 * knows whether this browser holds a valid kiosk cookie (the cookie is
 * httpOnly, and a rotated password leaves one behind that looks fine), so a
 * 401 from GET /station is the lock, and nothing about it is stored. Nothing
 * personal is stored either — who stands at the table lives in
 * `workplace_bindings` and arrives with every poll.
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

    const unlock = async (password: string) => {
        // Rejects with the server's sentence on a wrong password, which the
        // unlock screen shows. On success the refetch carries the new cookie
        // and the screen below moves to READY by itself.
        await authApi.unlockKiosk(password);
        await queryClient.invalidateQueries({ queryKey: productionKeys.station(code) });
    };

    const error = station.error;

    if (error instanceof ApiError && error.status === 401) {
        return (
            <div className={STATION_ROOT}>
                <div className={STATE_SCREEN}>
                    {/* The gate's own sentence, verbatim. It is what tells a
                        locked station from a station whose password was
                        rotated — «Пароль планшета змінено…» — and the unlock
                        card below cannot say which of the two this is. */}
                    <p role="alert" className="max-w-[40ch] text-xl font-semibold text-warning">
                        {stationErrorText(error)}
                    </p>
                    <KioskUnlockScreen onUnlock={unlock} />
                </div>
            </div>
        );
    }

    if (error instanceof ApiError && error.status < 500) {
        // Off the factory LAN (403), a table code nobody created (404): the
        // server's sentence names the repair, and the poll keeps asking, so a
        // cable plugged back in brings the station back without a touch.
        return (
            <div className={STATION_ROOT}>
                <div className={STATE_SCREEN}>
                    <p role="alert" className={STATE_TITLE}>
                        {stationErrorText(error)}
                    </p>
                </div>
            </div>
        );
    }

    if (station.data) {
        // A failed background poll keeps the last good screen: the badge in
        // the header says «Немає зв'язку», and a station that blanked itself
        // on every network blip would stop the table for nothing.
        return (
            <div className={STATION_ROOT}>
                <StationHeader
                    code={code}
                    view={station.data}
                    isError={station.isError}
                    updatedAt={station.dataUpdatedAt}
                />
                <div className={STATION_BODY}>
                    <div className={STATION_WORK}>
                        <StationWork code={code} view={station.data} />
                    </div>
                    {/* Slot: StationInstructions («З-11») mounts here, beside
                        the work area — the instructions for the current
                        article and this table's trade. Nothing is drawn until
                        that component exists. */}
                </div>
            </div>
        );
    }

    if (error) {
        // No answer at all and nothing to show: the backend is still booting
        // after a power cut, or the network is down.
        return (
            <div className={STATION_ROOT}>
                <div className={STATE_SCREEN}>
                    <p role="alert" className={STATE_TITLE}>
                        {stationErrorText(error)}
                    </p>
                    <p className={STATE_TEXT}>Станція сама спробує ще раз за пів хвилини.</p>
                    <div className="w-full max-w-[400px]">
                        <Button
                            size="xl"
                            variant="secondary"
                            isLoading={station.isFetching}
                            onClick={() => void station.refetch()}
                        >
                            Спробувати зараз
                        </Button>
                    </div>
                </div>
            </div>
        );
    }

    // The first answer is on its way from the same LAN. Blank, and the same
    // box as what replaces it, as App.tsx's RouteFallback: a spinner would be
    // a layout shift in waiting.
    return <div className="min-h-dvh bg-canvas" />;
}

/** The table's own screen, chosen by what the table is for. */
function StationWork({ code, view }: { code: string; view: StationView }) {
    const { workplace } = view;

    if (!workplace.is_active) {
        return (
            <div className={STATE_SCREEN}>
                <p className={STATE_TITLE}>
                    {`Стіл «${workplace.label_uk}» вимкнено. Попросіть керівника зміни увімкнути його.`}
                </p>
            </div>
        );
    }

    // Keyed by kind: a table switched from welding to soldering mid-shift is
    // a different screen, and must not carry the last one's feedback over.
    switch (workplace.station_kind) {
        case 'assembly':
            return <AssemblyStation key="assembly" code={code} view={view} />;
        case 'welding':
        case 'soldering':
            return (
                <WeldSolderStation
                    key={workplace.station_kind}
                    code={code}
                    view={view}
                    kind={workplace.station_kind}
                />
            );
        case 'testing':
            return <TestingStation key="testing" code={code} view={view} />;
        case null:
            return (
                <div className={STATE_SCREEN}>
                    <p className={STATE_TITLE}>
                        {`Стіл «${workplace.label_uk}» ще не налаштований: для нього не вибрано ділянку.`}
                    </p>
                    <p className={STATE_TEXT}>
                        Керівник зміни вибирає її в розділі «Робочі місця».
                    </p>
                </div>
            );
    }
}
