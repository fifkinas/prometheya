import { QRCodeSVG } from 'qrcode.react';

import { Spinner } from '@/components/ui';

const FRONTEND_URL = `${location.protocol}//${location.host}`;

const STEPS = [
    ['1', 'Відскануйте QR-код камерою телефона'],
    ['2', 'Підтвердіть імʼя у застосунку'],
    ['3', 'Друкуйте етикетки з планшета'],
] as const;

interface QrScreenProps {
    isConnected: boolean;
    wsSessionId: string;
}

/** The kiosk's idle face: the login QR, or the waiting banner when offline. */
export default function QrScreen({ isConnected, wsSessionId }: QrScreenProps) {
    return (
        <div className="flex w-full max-w-[1200px] animate-rise flex-col items-center gap-[4vmin] landscape:grid landscape:grid-cols-[auto_minmax(0,1fr)] landscape:gap-[6vmin]">
            {isConnected ? (
                <>
                    <div className="flex flex-col items-center">
                        {/* The white background here is not a theme choice but a scanner
                            requirement: a QR code only reads dark-on-light. */}
                        <div className="relative mb-[3vmin] max-w-full rounded-3xl bg-white p-[3vmin] shadow-2xl">
                            {/* key restarts the CSS animation on each new QR session */}
                            <svg
                                key={wsSessionId}
                                viewBox="0 0 100 100"
                                aria-hidden="true"
                                className="pointer-events-none absolute -inset-3 h-auto w-auto"
                            >
                                <circle
                                    cx="50"
                                    cy="50"
                                    r="48"
                                    fill="none"
                                    stroke="var(--p-line)"
                                    strokeWidth="1.5"
                                />
                                <circle
                                    cx="50"
                                    cy="50"
                                    r="48"
                                    fill="none"
                                    stroke="var(--p-accent)"
                                    strokeWidth="1.5"
                                    strokeLinecap="round"
                                    strokeDasharray="301.6"
                                    className="qr-ring"
                                    transform="rotate(-90 50 50)"
                                />
                            </svg>
                            {/* title: the svg carries role="img", and an image with no
                                name is a serious axe violation — a screen reader met
                                a large unlabeled graphic as the kiosk's whole face. */}
                            {/* The size prop is the intrinsic resolution; the
                                class sizes it to the screen's shorter side
                                («СК-17»), so a 1920×1080 monitor shows the code
                                large and a 1024×768 panel still fits it beside
                                the steps. */}
                            <QRCodeSVG
                                value={`${FRONTEND_URL}/?session=${wsSessionId}`}
                                size={512}
                                title="QR-код для входу"
                                className="h-auto w-[min(50vmin,480px)] max-w-full"
                            />
                        </div>
                        <h2 className="text-center text-st-title font-semibold tracking-tight text-ink-muted">
                            Відскануйте QR-код з телефона
                        </h2>
                    </div>

                    <ol className="flex flex-col gap-[3vmin]" aria-label="Як увійти">
                        {STEPS.map(([n, text]) => (
                            <li key={n} className="flex items-center gap-4">
                                <span
                                    aria-hidden="true"
                                    className="flex size-[clamp(40px,6vmin,64px)] shrink-0 items-center justify-center rounded-full bg-surface-raised text-st-body font-semibold text-accent-text"
                                >
                                    {n}
                                </span>
                                <span className="text-st-header text-ink">{text}</span>
                            </li>
                        ))}
                    </ol>
                </>
            ) : (
                <div className="flex items-center justify-center gap-3 text-center text-st-title font-semibold text-danger landscape:col-span-2">
                    <Spinner size="sm" label="Очікування сервера" />
                    Очікування сервера…
                </div>
            )}
        </div>
    );
}
