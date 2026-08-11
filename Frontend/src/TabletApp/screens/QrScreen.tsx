import { QRCodeSVG } from 'qrcode.react';

const FRONTEND_URL = `${location.protocol}//${location.host}`;

interface QrScreenProps {
    isConnected: boolean;
    wsSessionId: string;
}

/** The kiosk's idle face: the login QR, or the waiting banner when offline. */
export default function QrScreen({ isConnected, wsSessionId }: QrScreenProps) {
    return (
        <div className="flex w-full max-w-[800px] animate-rise flex-col items-center px-5 py-10">
            {isConnected ? (
                <>
                    {/* The white background here is not a theme choice but a scanner
                        requirement: a QR code only reads dark-on-light. */}
                    <div className="mb-10 rounded-3xl bg-white p-8 shadow-2xl">
                        {/* title: the svg carries role="img", and an image with no
                            name is a serious axe violation — a screen reader met
                            a large unlabeled graphic as the kiosk's whole face. */}
                        <QRCodeSVG
                            value={`${FRONTEND_URL}/?session=${wsSessionId}`}
                            size={320}
                            title="QR-код для входу"
                        />
                    </div>
                    <h2 className="text-center text-4xl font-bold tracking-wide text-ink-muted">
                        Відскануйте QR-код з телефона
                    </h2>
                </>
            ) : (
                <div className="animate-pulse text-center text-6xl font-black uppercase tracking-widest text-danger">
                    Очікування сервера…
                </div>
            )}
        </div>
    );
}
