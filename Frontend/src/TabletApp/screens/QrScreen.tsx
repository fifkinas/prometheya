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
        <div className="flex w-full max-w-[800px] animate-rise flex-col items-center px-5 py-10 lg:grid lg:grid-cols-[2fr_3fr] lg:items-center lg:gap-10">
            {isConnected ? (
                <>
                    <div className="flex flex-col items-center">
                        {/* The white background here is not a theme choice but a scanner
                            requirement: a QR code only reads dark-on-light. */}
                        <div className="relative mb-10 max-w-full rounded-3xl bg-white p-4 sm:p-8 shadow-2xl">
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
                            {/* 320px plus 64px of white padding is wider than a
                                phone. The size prop stays as the intrinsic
                                resolution; the class lets it scale down. */}
                            <QRCodeSVG
                                value={`${FRONTEND_URL}/?session=${wsSessionId}`}
                                size={320}
                                title="QR-код для входу"
                                className="h-auto w-full max-w-[320px]"
                            />
                        </div>
                        <h2 className="text-center text-2xl font-semibold tracking-tight text-ink-muted">
                            Відскануйте QR-код з телефона
                        </h2>
                    </div>

                    <ol className="mt-10 flex flex-col gap-5 lg:mt-0" aria-label="Як увійти">
                        {STEPS.map(([n, text]) => (
                            <li key={n} className="flex items-center gap-4">
                                <span
                                    aria-hidden="true"
                                    className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-surface-raised text-base font-semibold text-accent-text"
                                >
                                    {n}
                                </span>
                                <span className="text-xl text-ink">{text}</span>
                            </li>
                        ))}
                    </ol>
                </>
            ) : (
                <div className="flex items-center justify-center gap-3 text-center text-2xl font-semibold text-danger lg:col-span-2">
                    <Spinner size="sm" label="Очікування сервера" />
                    Очікування сервера…
                </div>
            )}
        </div>
    );
}
