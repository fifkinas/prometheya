import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { QRCodeSVG } from 'qrcode.react';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import { authKeys } from '@/api/queryKeys';
import { Avatar, Button, Modal } from '@/components/ui';
import { refusalText } from '@/features/workplace/useTakeTable';

/** The server's own lifetime of a code (`phone_badges.PHONE_BADGE_TTL_SECONDS`). */
export const BADGE_LIFETIME_MS = 90_000;

/**
 * D2's sentence. A phone with no server has no code, because the code is the
 * server's; the two other ways in work without one.
 */
export const BADGE_OFFLINE =
    "Немає зв'язку з сервером — скористайтеся друкованим бейджем або QR столу";

const RING_RADIUS = 24;
const RING_LENGTH = 2 * Math.PI * RING_RADIUS;

/** What is left of the code: the ring and the number say the same thing. */
function BadgeRing({ secondsLeft }: { secondsLeft: number }) {
    const spent = 1 - secondsLeft / (BADGE_LIFETIME_MS / 1000);
    return (
        <div
            role="timer"
            aria-label={`Код оновиться за ${secondsLeft} с`}
            className="relative h-14 w-14 shrink-0"
        >
            <svg viewBox="0 0 56 56" aria-hidden="true" className="h-full w-full -rotate-90">
                <circle
                    cx="28"
                    cy="28"
                    r={RING_RADIUS}
                    fill="none"
                    strokeWidth="4"
                    className="stroke-line"
                />
                <circle
                    cx="28"
                    cy="28"
                    r={RING_RADIUS}
                    fill="none"
                    strokeWidth="4"
                    strokeLinecap="round"
                    strokeDasharray={RING_LENGTH}
                    strokeDashoffset={RING_LENGTH * spent}
                    className="stroke-accent transition-[stroke-dashoffset] duration-1000 ease-linear motion-reduce:transition-none"
                />
            </svg>
            <span
                aria-hidden="true"
                className="absolute inset-0 flex items-center justify-center text-sm font-semibold tabular-nums text-ink"
            >
                {secondsLeft}
            </span>
        </div>
    );
}

interface MyBadgeProps {
    name: string;
    /** The post as the person reads it; absent when the profile has not answered. */
    post?: string | undefined;
    /** The photograph at full size; absent, and the placeholder stands in its place. */
    photoSrc?: string | undefined;
    onClose: () => void;
}

/**
 * «Мій бейдж» («Т-7»): the card a person holds up to the table's scanner.
 *
 * The code is one read or ninety seconds, so it lives in this view's query and
 * nowhere else: `gcTime: 0` drops it with the view, it is never on screen as
 * digits and never a title on the symbol. The next one is asked for when the
 * ring ends. A code past its ring is not drawn: a dead symbol held up to a
 * scanner reads as the scanner's fault. A failed read draws no symbol either,
 * and `networkMode: 'always'` makes a phone with no network fail and say so
 * rather than wait in silence.
 *
 * Dark screen, white block: the ground under the symbol is the one thing here
 * the theme may not choose, because a scanner reads the symbol off its quiet
 * zone. `marginSize={4}` is that zone, and the block is 78 % of the width so a
 * version-1 symbol's module stays near 10 px on a 375 px phone.
 */
export function MyBadge({ name, post, photoSrc, onClose }: MyBadgeProps) {
    const badge = useQuery({
        queryKey: authKeys.myBadge(),
        queryFn: authApi.getMyBadge,
        retry: false,
        gcTime: 0,
        staleTime: BADGE_LIFETIME_MS,
        refetchInterval: BADGE_LIFETIME_MS,
        networkMode: 'always',
    });

    const [now, setNow] = useState(() => Date.now());
    useEffect(() => {
        const tick = window.setInterval(() => setNow(Date.now()), 1000);
        return () => window.clearInterval(tick);
    }, []);

    const leftMs = badge.dataUpdatedAt + BADGE_LIFETIME_MS - now;
    const secondsLeft = Math.min(BADGE_LIFETIME_MS / 1000, Math.max(0, Math.ceil(leftMs / 1000)));
    const code = !badge.isError && badge.data && secondsLeft > 0 ? badge.data.code : null;

    return (
        <Modal isOpen onClose={onClose} placement="fullscreen" chrome={false} ariaLabel="Мій бейдж">
            {/* The tap on the card closes it, as the design says; the keyboard
                has Escape and the button below, so the card needs no key
                handler of its own. */}
            {/* eslint-disable-next-line jsx-a11y/no-static-element-interactions, jsx-a11y/click-events-have-key-events */}
            <div
                onClick={onClose}
                className="flex min-h-dvh w-full flex-col items-center gap-3 bg-canvas p-4"
            >
                <div className="flex w-full max-w-lg items-center gap-3">
                    <Avatar name={name} src={photoSrc} size="2xl" />
                    <div className="min-w-0">
                        <p className="break-words text-xl font-semibold leading-tight text-ink">
                            {name}
                        </p>
                        {post && <p className="mt-1 text-sm text-ink-muted">{post}</p>}
                    </div>
                </div>

                {badge.isError ? (
                    <div className="flex w-full max-w-lg flex-1 flex-col justify-center gap-4">
                        <p role="alert" className="text-lg font-semibold leading-relaxed text-ink">
                            {badge.error instanceof ApiError
                                ? refusalText(badge.error, BADGE_OFFLINE)
                                : BADGE_OFFLINE}
                        </p>
                        <Button
                            size="lg"
                            variant="secondary"
                            isLoading={badge.isFetching}
                            onClick={(event) => {
                                event.stopPropagation();
                                void badge.refetch();
                            }}
                        >
                            Спробувати ще раз
                        </Button>
                    </div>
                ) : (
                    <>
                        <div
                            data-testid="badge-symbol"
                            className="aspect-square w-[min(78vw,60dvh)] shrink-0 rounded-md bg-scan-ground"
                        >
                            {code && (
                                <QRCodeSVG
                                    value={code}
                                    level="M"
                                    marginSize={4}
                                    size={512}
                                    aria-hidden="true"
                                    className="h-full w-full"
                                />
                            )}
                        </div>
                        <div className="flex w-full max-w-lg items-center justify-center gap-3">
                            {code ? (
                                <BadgeRing secondsLeft={secondsLeft} />
                            ) : (
                                <p role="status" className="py-4 text-sm text-ink-muted">
                                    Готуємо код…
                                </p>
                            )}
                            <p className="text-lg font-semibold text-ink">
                                Покажіть сканеру на столі
                            </p>
                        </div>
                        <p className="text-center text-sm text-ink-muted">
                            Сканер не читає — додайте яскравості екрана.
                        </p>
                    </>
                )}

                <Button
                    size="lg"
                    variant="secondary"
                    className="mt-auto w-full max-w-lg"
                    onClick={(event) => {
                        event.stopPropagation();
                        onClose();
                    }}
                >
                    Назад
                </Button>
            </div>
        </Modal>
    );
}
