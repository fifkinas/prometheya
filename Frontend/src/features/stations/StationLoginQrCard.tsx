import { QRCodeSVG } from 'qrcode.react';

import type { StationLoginQr } from '@/hooks/useStationLoginQr';

// The kiosk's exact string (TabletApp/screens/QrScreen.tsx), so the phone's
// login page reads `?session=` the way it always has.
const FRONTEND_URL = `${location.protocol}//${location.host}`;

/** Intrinsic size of the symbol; the free table's own bind code is 320 px. */
const QR_SIZE = 160;

/**
 * «Вхід з телефону» — the code a new person scans to sign in at all
 * («СК-9a», 24.10.2026), on every station screen, free or occupied.
 *
 * Small and in a corner on purpose. A free table already shows its 320 px
 * bind code (`/w/<code>`), and the two must not be mistaken for one another:
 * this one is scanned once, the first time a phone meets the site, and then
 * the person scans the table's. An occupied table shows no other code, and
 * the second seat must still be able to sign in.
 *
 * Gone when the server says the kiosk is locked: the page's lock card takes
 * the screen, and a code nobody can use is not left beside it.
 */
export default function StationLoginQrCard({ qr }: { qr: StationLoginQr }) {
    if (qr.locked) return null;

    return (
        <section
            aria-label="Вхід з телефону"
            className="flex items-center gap-4 rounded-2xl border border-line bg-surface p-3"
        >
            {/* White, and not a token: a camera reads the symbol off the
                quiet zone around it, whatever theme the wall is set to. */}
            <div className="shrink-0 rounded-xl bg-white p-2">
                {qr.sessionId ? (
                    <QRCodeSVG
                        value={`${FRONTEND_URL}/?session=${qr.sessionId}`}
                        size={QR_SIZE}
                        title="QR-код для входу з телефону"
                    />
                ) : (
                    // The same box while the code is on its way, so the work
                    // area above does not jump when it arrives.
                    <div className="size-40" />
                )}
            </div>
            <div className="flex max-w-[24ch] flex-col gap-1">
                <p className="text-xl font-semibold text-ink">Вхід з телефону (перший раз)</p>
                {qr.signedIn ? (
                    <p role="status" className="text-lg font-semibold text-success">
                        {qr.signedIn.name && <span className="block">{qr.signedIn.name}</span>}
                        Вхід виконано — тепер відскануйте код стола
                    </p>
                ) : (
                    <p className="text-base text-ink-muted">
                        {qr.sessionId
                            ? 'Код оновлюється сам'
                            : "Код з'явиться, щойно станція з'єднається з сервером"}
                    </p>
                )}
            </div>
        </section>
    );
}
