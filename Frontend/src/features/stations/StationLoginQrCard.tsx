import { useLayoutEffect } from 'react';
import { QRCodeSVG } from 'qrcode.react';

import type { StationLoginQr } from '@/hooks/useStationLoginQr';

import { signedInText, useStationLogin } from './stationLogin';

// The kiosk's exact string (TabletApp/screens/QrScreen.tsx): the phone's
// login page reads `?session=`, and since «СК-23» the code behind it is the
// table's, so the same page signs the phone in and seats it.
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
                    title="QR-код стола для входу з телефону"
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
                {signedInText(qr.signedIn.name, qr.signedIn.seated)}
            </p>
        );
    }
    if (qr.error) {
        // The server's own sentence: which repair it is is the server's to say.
        return (
            <p role="alert" className="text-st-header font-semibold text-danger">
                {qr.error}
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
 * The table's one code («СК-23», P-10 D1) as the header's «QR входу» window
 * shows it («СК-17»): at an occupied table, and wherever the work area is
 * busy. The same code as the free table's tile — a phone that scans it signs
 * in and sits down here, or is shown who holds the table and asked whether
 * to take it.
 *
 * Gone when the server says the kiosk is locked: the page's lock card takes
 * the screen, and a code nobody can use is not left beside it.
 */
export default function StationLoginQrCard({ qr }: { qr: StationLoginQr }) {
    if (qr.locked) return null;

    return (
        <section aria-label="Код стола" className="flex flex-col items-center gap-4">
            <LoginSymbol sessionId={qr.sessionId} size="h-[min(52vmin,420px)]" />
            <div className="flex max-w-[36ch] flex-col gap-1 text-center">
                <p className="text-st-header font-semibold text-ink">
                    Сісти за цей стіл з телефону
                </p>
                <p className="text-st-body text-ink">
                    Наведіть камеру телефона на код. Якщо стіл зайнятий, телефон запитає, чи
                    пересісти.
                </p>
                <LoginCaption qr={qr} />
            </div>
        </section>
    );
}

/**
 * The free table's whole work area («СК-17», the owner, 29.10.2026): with
 * nobody at the table, the table's one code IS the screen — large, with the
 * table's name and what to do next. The first seat replaces it, and the
 * header's «QR входу» takes over.
 *
 * Since «СК-23» one scan of it signs the phone in AND seats it here; the
 * badge and the password are the two ways in without a phone.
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
            aria-label="Код стола"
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
                <p className="text-st-header font-semibold text-ink">Сісти за стіл з телефону</p>
                <p className="text-st-body text-ink">
                    Наведіть камеру телефона на цей код — ви увійдете і сядете за цей стіл. Першого
                    разу телефон попросить ваш номер. Без телефона — прикладіть бейдж до сканера
                    стола або натисніть «Увійти паролем».
                </p>
                <LoginCaption qr={login.qr} />
            </div>
        </section>
    );
}
