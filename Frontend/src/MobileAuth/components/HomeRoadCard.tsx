import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Check, ChevronRight } from 'lucide-react';

import { authApi } from '@/api/authService';
import { homeApi } from '@/api/home.api';
import { authKeys } from '@/api/queryKeys';
import { Button } from '@/components/ui';
import type { ProfileFocus } from '@/features/profile/MyProfileModal';
import { formatKyivMoment } from '@/features/workplace/kyivTime';

/** Which block of «Мій профіль» a step opens. */
export type HomeRoadStep = ProfileFocus;

/** «Не зараз» is remembered per person on this phone, never sent anywhere. */
export const HOME_ROAD_NOT_NOW_KEY = (who: string) => `prometheya.homeRoad.notNow.${who}`;

function readNotNow(who: string): boolean {
    try {
        return window.localStorage.getItem(HOME_ROAD_NOT_NOW_KEY(who)) === '1';
    } catch {
        // A private tab or a full storage: the card simply shows again.
        return false;
    }
}

function writeNotNow(who: string): void {
    try {
        window.localStorage.setItem(HOME_ROAD_NOT_NOW_KEY(who), '1');
    } catch {
        // Hidden for this visit only; nothing else depends on it.
    }
}

interface HomeRoadCardProps {
    /** The payroll number: «Не зараз» belongs to the person, not to the browser. */
    workerNumber: string;
    /** Open «Мій профіль» at the block the step names. */
    onOpen: (step: HomeRoadStep) => void;
}

/**
 * «Зарплата й виробіток з дому — два кроки» on the cabinet's first screen («СК-50», P-185 L4).
 *
 * The plant's switch has been on since 05.12.2026 and almost nobody had taken the
 * road: nothing on the phone said it existed. So the first screen says it, in the
 * two steps the road is — «Підключити Telegram», then
 * «Задати пароль для входу з дому» — until both are done or the person presses
 * «Не зараз».
 *
 * No route of its own: it reads what the two blocks of «Мій профіль» read, under
 * their keys — `telegram_bound` from the profile, `enabled`, `switch_on` and
 * `belt_lifts_at` from the home block's state. Not drawn while the switch is off,
 * for a password post (its door from home is the management login), and on a
 * table session, whose profile read the server refuses. Under the 2 h belt of a
 * just-bound phone both routes refuse, so the card says when they will not.
 */
export function HomeRoadCard({ workerNumber, onOpen }: HomeRoadCardProps) {
    const [notNow, setNotNow] = useState(() => readNotNow(workerNumber));

    const profile = useQuery({
        queryKey: authKeys.myProfile(),
        queryFn: authApi.getProfile,
        retry: false,
    });
    const plainWorker = profile.data !== undefined && profile.data.password_login !== true;
    const state = useQuery({
        queryKey: authKeys.myHomeLogin(),
        queryFn: homeApi.blockState,
        retry: false,
        enabled: plainWorker && !notNow,
    });

    if (notNow || !plainWorker || state.data?.switch_on !== true) return null;
    const telegramDone = profile.data?.telegram_bound === true;
    const passwordDone = state.data.enabled;
    if (telegramDone && passwordDone) return null;
    const beltAt = state.data.belt_lifts_at ?? null;

    const steps: { step: HomeRoadStep; label: string; done: boolean }[] = [
        { step: 'telegram', label: 'Підключити Telegram', done: telegramDone },
        { step: 'home', label: 'Задати пароль для входу з дому', done: passwordDone },
    ];

    return (
        <section
            aria-label="Зарплата й виробіток з дому"
            data-card="home-road"
            className="flex min-w-0 flex-col gap-2.5 rounded-lg border border-line bg-surface px-4 py-3.5"
        >
            <h2 className="m-0 text-[15px] leading-snug font-bold text-ink">
                Зарплата й виробіток з дому — два кроки
            </h2>
            <ol className="m-0 flex list-none flex-col gap-2 p-0">
                {steps.map(({ step, label, done }, index) =>
                    done ? (
                        <li
                            key={step}
                            data-step={step}
                            data-done="true"
                            className="flex min-h-12 items-center gap-3 px-1 text-[15px] text-ink-muted"
                        >
                            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-success/15 text-success">
                                <Check size={16} aria-label="Зроблено" />
                            </span>
                            <span>{label}</span>
                        </li>
                    ) : (
                        <li key={step} data-step={step}>
                            <button
                                type="button"
                                onClick={() => onOpen(step)}
                                className="flex min-h-12 w-full items-center gap-3 rounded-md border border-line bg-surface-raised px-3 text-left text-[15px] font-semibold text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                            >
                                <span
                                    aria-hidden="true"
                                    className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-line-strong text-sm tabular-nums"
                                >
                                    {index + 1}
                                </span>
                                <span className="min-w-0 flex-1">{label}</span>
                                <ChevronRight
                                    size={20}
                                    aria-hidden="true"
                                    className="shrink-0 text-ink-subtle"
                                />
                            </button>
                        </li>
                    ),
                )}
            </ol>
            {beltAt && (
                <p role="status" className="m-0 text-sm font-semibold text-ink">
                    {`Можна буде о ${formatKyivMoment(beltAt)} — цей телефон щойно прив'язано`}
                </p>
            )}
            <Button
                variant="ghost"
                size="sm"
                className="self-start"
                onClick={() => {
                    writeNotNow(workerNumber);
                    setNotNow(true);
                }}
            >
                Не зараз
            </Button>
        </section>
    );
}
