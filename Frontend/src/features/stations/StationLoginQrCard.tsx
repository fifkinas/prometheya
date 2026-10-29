import { useLayoutEffect } from 'react';
import { QRCodeSVG } from 'qrcode.react';

import type { StationLoginQr } from '@/hooks/useStationLoginQr';

import { useStationLogin } from './stationLogin';

// The kiosk's exact string (TabletApp/screens/QrScreen.tsx), so the phone's
// login page reads `?session=` the way it always has.
const FRONTEND_URL = `${location.protocol}//${location.host}`;

/**
 * Intrinsic size of the symbol. The box it sits in decides the size on
 * screen; this only has to be large enough that the browser never scales a
 * small bitmap up.
 */
const QR_SIZE = 512;

function LoginSymbol({ sessionId, size }: { sessionId: string | null; size: string }) {
    // White, and not a token: a camera reads the symbol off the quiet zone
    // around it, whatever theme the wall is set to.
    return (
        <div className={`aspect-square shrink-0 rounded-lg bg-white p-[2vmin] ${size}`}>
            {sessionId ? (
                <QRCodeSVG
                    value={`${FRONTEND_URL}/?session=${sessionId}`}
                    size={QR_SIZE}
                    title="QR-код для входу з телефону"
                    className="h-full w-full"
                />
            ) : (
                // The same box while the code is on its way, so nothing
                // around it moves when it arrives.
                <div className="h-full w-full" />
            )}
        </div>
    );
}

function LoginCaption({ qr }: { qr: StationLoginQr }) {
    if (qr.signedIn) {
        return (
            <p role="status" className="text-st-header font-semibold text-success">
                {qr.signedIn.name && <span className="block">{qr.signedIn.name}</span>}
                Вхід виконано — тепер відскануйте код стола
            </p>
        );
    }
    return (
        <p className="text-st-body text-ink-muted">
            {qr.sessionId
                ? 'Код оновлюється сам'
                : "Код з'явиться, щойно станція з'єднається з сервером"}
        </p>
    );
}

/**
 * «Вхід з телефону» — the code a new person scans to sign in at all
 * («СК-9a», 24.10.2026), as the header's «QR входу» window shows it
 * («СК-17»): at an occupied table, and wherever the work area is busy.
 *
 * Gone when the server says the kiosk is locked: the page's lock card takes
 * the screen, and a code nobody can use is not left beside it.
 */
export default function StationLoginQrCard({ qr }: { qr: StationLoginQr }) {
    if (qr.locked) return null;

    return (
        <section aria-label="Вхід з телефону" className="flex flex-col items-center gap-4">
            <LoginSymbol sessionId={qr.sessionId} size="h-[min(52vmin,420px)]" />
            <div className="flex max-w-[36ch] flex-col gap-1 text-center">
                <p className="text-st-header font-semibold text-ink">
                    Вхід з телефону (перший раз)
                </p>
                <LoginCaption qr={qr} />
            </div>
        </section>
    );
}

/**
 * The free table's whole work area («СК-17», the owner, 29.10.2026): with
 * nobody at the table, the login code IS the screen — large, with the table's
 * name and what to do next. The first scan or the first press replaces it,
 * and the header's «QR входу» takes over.
 *
 * The wording is the honest order of things: this code signs a phone in;
 * the table becomes a person's by its own sticker or by a badge, which is
 * what the line under it says. The two are never on screen at once, so they
 * cannot be mistaken for each other.
 */
export function LoginQrTile() {
    const login = useStationLogin();
    const setTileShown = login?.setTileShown;

    // Told before paint, so the header never draws «QR входу» for one frame
    // beside the code itself.
    useLayoutEffect(() => {
        if (!setTileShown) return;
        setTileShown(true);
        return () => setTileShown(false);
    }, [setTileShown]);

    if (!login || login.qr.locked) return null;

    return (
        <section
            aria-label="Вхід з телефону"
            className="flex h-full min-h-0 items-center justify-center gap-[5vmin] portrait:flex-col"
        >
            <LoginSymbol
                sessionId={login.qr.sessionId}
                size="h-[min(60vmin,100%)] portrait:h-auto portrait:w-[min(60vmin,100%)]"
            />
            <div className="flex max-w-[34ch] flex-col gap-[2vmin]">
                <p className="text-st-battery font-bold text-ink">
                    {`Стіл «${login.tableLabel}» вільний`}
                </p>
                <p className="text-st-header font-semibold text-ink">
                    Вхід з телефону (перший раз)
                </p>
                <p className="text-st-body text-ink">
                    Відскануйте цей код телефоном — і ви увійдете. Щоб зайняти стіл, відскануйте
                    телефоном QR на столі або прикладіть свій бейдж до сканера стола.
                </p>
                <LoginCaption qr={login.qr} />
            </div>
        </section>
    );
}
