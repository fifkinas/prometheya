import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { QRCodeSVG } from 'qrcode.react';
import { ChevronLeft, Sun } from 'lucide-react';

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

const RING_RADIUS = 28;
const RING_LENGTH = 2 * Math.PI * RING_RADIUS;

/** What is left of the code: the ring and the number say the same thing. */
function BadgeRing({ secondsLeft }: { secondsLeft: number }) {
    const spent = 1 - secondsLeft / (BADGE_LIFETIME_MS / 1000);
    return (
        <div
            role="timer"
            aria-label={`Код оновиться за ${secondsLeft} с`}
            className="relative h-16 w-16 shrink-0"
        >
            <svg viewBox="0 0 64 64" aria-hidden="true" className="h-full w-full -rotate-90">
                <circle
                    cx="32"
                    cy="32"
                    r={RING_RADIUS}
                    fill="none"
                    strokeWidth="5"
                    className="stroke-badge-track"
                />
                <circle
                    cx="32"
                    cy="32"
                    r={RING_RADIUS}
                    fill="none"
                    strokeWidth="5"
                    strokeLinecap="round"
                    strokeDasharray={RING_LENGTH}
                    strokeDashoffset={RING_LENGTH * spent}
                    className="stroke-accent transition-[stroke-dashoffset] duration-1000 ease-linear motion-reduce:transition-none"
                />
            </svg>
            <span
                aria-hidden="true"
                className="absolute inset-0 flex items-center justify-center text-[22px] font-extrabold tabular-nums text-badge-ink"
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
 * The whole card stands on the white scan ground since «Р-27» pass 2 (the
 * owner's approved round-2 picture): the ground under the symbol is the one
 * thing here the theme may not choose, because a scanner reads the symbol off
 * its quiet zone, and a white card with dark ink around it is what the
 * picture drew. `marginSize={4}` is that zone. The block is the phone's full
 * width less the 16 px gutters, capped at 60 % of the height so the ring and
 * the instruction stay on the same screen — on a 360 px phone a version-1
 * symbol's module is then about 11 px.
 *
 * The face stays, small, beside the name at the foot: the person who reads the
 * card at a table compares it with whoever is holding the phone.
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
                has Escape and «Назад», so the card needs no key handler of
                its own. */}
            {/* eslint-disable-next-line jsx-a11y/no-static-element-interactions, jsx-a11y/click-events-have-key-events */}
            <div
                onClick={onClose}
                className="flex min-h-dvh w-full flex-col items-center gap-4 bg-scan-ground p-4 text-badge-ink"
            >
                <div className="flex w-full items-center justify-between">
                    <button
                        type="button"
                        onClick={(event) => {
                            event.stopPropagation();
                            onClose();
                        }}
                        className="inline-flex min-h-11 items-center gap-1.5 rounded-md pr-2.5 pl-1 text-base font-semibold text-badge-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                    >
                        <ChevronLeft size={20} aria-hidden="true" />
                        Назад
                    </button>
                    <h1 className="m-0 text-[17px] font-bold">Мій бейдж</h1>
                    <span aria-hidden="true" className="min-w-[84px]" />
                </div>

                {badge.isError ? (
                    <div className="flex w-full flex-1 flex-col justify-center gap-4">
                        <p role="alert" className="text-lg leading-relaxed font-semibold">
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
                            className="aspect-square w-[min(calc(100vw-32px),60dvh)] shrink-0 bg-scan-ground"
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
                        {code ? (
                            <BadgeRing secondsLeft={secondsLeft} />
                        ) : (
                            <p role="status" className="py-4 text-sm text-badge-muted">
                                Готуємо код…
                            </p>
                        )}
                        <p className="m-0 text-center text-[22px] leading-tight font-bold">
                            Покажіть сканеру на столі
                        </p>
                        <p className="m-0 text-center text-[15px] leading-normal text-badge-muted">
                            Код живе 90 секунд і оновлюється сам.
                        </p>
                        <div className="flex w-full items-start gap-2.5 rounded-lg border border-badge-tip-line bg-badge-tip px-3.5 py-3 text-sm text-badge-muted">
                            <Sun size={20} aria-hidden="true" className="shrink-0 text-badge-sun" />
                            <span>Сканер не читає — додайте яскравості екрана.</span>
                        </div>
                    </>
                )}

                <div className="mt-auto flex items-center gap-2.5 text-[15px] text-badge-muted">
                    <Avatar name={name} src={photoSrc} size="sm" />
                    <span>
                        <span className="break-words">{name}</span>
                        {post && (
                            <>
                                {' · '}
                                <span>{post}</span>
                            </>
                        )}
                    </span>
                </div>
            </div>
        </Modal>
    );
}
